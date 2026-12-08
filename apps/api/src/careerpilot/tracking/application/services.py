"""Tracking: applications, their status, interviews, notes, the package and statistics.

Every status change goes through `plan_move` (the transition table) and writes one event in
the same transaction. Submission is always made by the user (ADR-0015).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import ConflictError, NotFoundError, ValidationFailedError
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import get_logger
from careerpilot.tracking.application.ports import (
    Applicant,
    DraftInfo,
    Drafts,
    EventPublisher,
    EvidenceFiles,
    JobInfo,
    Jobs,
    TrackingRepository,
)
from careerpilot.tracking.domain.applications import (
    Actor,
    Application,
    CloseReason,
    DocumentsUsed,
    Event,
    Interview,
    InterviewKind,
    InterviewOutcome,
    Move,
    Note,
    Status,
    allowed,
    apply_move,
    draft_path,
    plan_move,
)
from careerpilot.tracking.domain.package import (
    INSTRUCTIONS,
    Answer,
    CheckItem,
    MethodGuess,
    checklist,
    detect_method,
    prepared_answers,
)
from careerpilot.tracking.domain.stats import Stats, compute

EVENT = "tracking.status"
log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Package:
    application: Application
    job: JobInfo
    method: MethodGuess
    instructions: list[str]
    draft: DraftInfo | None
    answers: list[Answer]
    checklist: list[CheckItem]


@dataclass(frozen=True, slots=True)
class Submitted:
    application: Application
    warnings: list[str]


@dataclass(slots=True)
class TrackingService:
    tx: TxFactory
    repo: Callable[[Tx], TrackingRepository]
    jobs: Jobs
    drafts: Drafts
    applicant: Applicant
    evidence: EvidenceFiles
    events: Callable[[Tx], EventPublisher]
    audit: Callable[[Tx], AuditLog]
    clock: Clock = utcnow

    # ----- applications -----------------------------------------------------------------------

    async def track(self, user_id: UUID, posting_id: UUID) -> tuple[Application, bool]:
        """Start tracking a job (idempotent). Returns the application and whether it is new.

        A job may already have a CV and letter: the application catches up with the draft."""
        await self.jobs.job(user_id, posting_id)  # 404 when not the user's job
        async with self.tx(user_id) as tx:
            app = await self.repo(tx).for_posting(posting_id)
            created = app is None
            if app is None:
                app = await self._create(tx, user_id, posting_id, Actor.USER)
        draft = await self.drafts.for_posting(user_id, posting_id)
        if draft is not None:
            await self.sync_draft(user_id, posting_id, draft.status)
            app = await self.get(user_id, app.id)
        return app, created

    async def _create(self, tx: Tx, user_id: UUID, posting_id: UUID, actor: Actor) -> Application:
        now = self.clock()
        app = Application(
            id=uuid7(),
            user_id=user_id,
            posting_id=posting_id,
            status=Status.QUALIFIED,
            created_at=now,
            updated_at=now,
            status_changed_at=now,
        )
        repo = self.repo(tx)
        await repo.add(app)
        await repo.add_event(
            Event(uuid7(), user_id, app.id, None, Status.QUALIFIED, actor, False, None, now)
        )
        await self.events(tx).publish(user_id, EVENT, _payload(app))
        return app

    async def get(self, user_id: UUID, app_id: UUID) -> Application:
        async with self.tx(user_id) as tx:
            return await self._load(tx, app_id)

    async def for_posting(self, user_id: UUID, posting_id: UUID) -> Application | None:
        async with self.tx(user_id) as tx:
            return await self.repo(tx).for_posting(posting_id)

    async def list_applications(
        self, user_id: UUID, statuses: frozenset[Status] | None = None, limit: int = 200
    ) -> list[Application]:
        async with self.tx(user_id) as tx:
            return await self.repo(tx).list_apps(statuses, limit)

    async def move(
        self,
        user_id: UUID,
        app_id: UUID,
        dst: Status,
        *,
        reason: str | None = None,
        force: bool = False,
        close_reason: CloseReason | None = None,
    ) -> Application:
        if dst is Status.SUBMITTED and not force:
            raise ConflictError(
                "Mark the application as submitted to record when and with what you applied",
                code="USE_SUBMISSION",
            )
        async with self.tx(user_id) as tx:
            app = await self._load(tx, app_id, lock=True)
            move = plan_move(
                app, dst, Actor.USER, reason=reason, force=force, close_reason=close_reason
            )
            await self._apply(tx, app, move, close_reason)
            if move.forced:
                await self.audit(tx).append(
                    AuditEntry(
                        actor="user",
                        action="application.status_forced",
                        outcome="success",
                        user_id=user_id,
                        target_type="application",
                        target_id=str(app.id),
                        data={"from": move.src.value, "to": move.dst.value},
                    )
                )
        return app

    async def submit(
        self,
        user_id: UUID,
        app_id: UUID,
        *,
        submitted_at: datetime | None,
        documents_used: DocumentsUsed,
        evidence_document_id: UUID | None,
        note: str | None,
    ) -> Submitted:
        """The user applied on the employer's side and says so. Nothing is sent from here."""
        now = self.clock()
        when = submitted_at or now
        if when > now + timedelta(days=1):
            raise ValidationFailedError(
                "The submission date cannot be in the future",
                code="DATE_IN_FUTURE",
                errors=[{"loc": ["body", "submitted_at"], "msg": "in the future", "type": "value"}],
            )
        async with self.tx(user_id) as tx:
            app = await self._load(tx, app_id)
        if evidence_document_id is not None:
            await self.evidence.check(user_id, evidence_document_id)
        draft = await self.drafts.for_posting(user_id, app.posting_id)
        warnings: list[str] = []
        draft_id: UUID | None = None
        if documents_used is DocumentsUsed.APPROVED_DRAFT:
            if draft is None or draft.status != "approved":
                raise ConflictError(
                    "This job has no approved CV and letter. Approve them first, or say you "
                    "used your own documents.",
                    code="DRAFT_NOT_APPROVED",
                )
            draft_id = draft.id
        elif draft is not None and draft.status == "review":
            warnings.append("Your CV and letter here were not approved; you used your own.")
        async with self.tx(user_id) as tx:
            app = await self._load(tx, app_id, lock=True)
            if not allowed(app.status, Status.SUBMITTED, Actor.USER):
                raise ConflictError(
                    f"An application that is {app.status.value} cannot be marked as submitted",
                    code="TRANSITION_NOT_ALLOWED",
                )
            move = plan_move(app, Status.SUBMITTED, Actor.USER, reason=note)
            app.submitted_at = when
            app.documents_used = documents_used
            app.submitted_draft_id = draft_id
            app.evidence_document_id = evidence_document_id
            app.submission_note = note.strip() if note and note.strip() else None
            await self._apply(tx, app, move, None)
            await self.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action="application.marked_submitted",
                    outcome="success",
                    user_id=user_id,
                    target_type="application",
                    target_id=str(app.id),
                    data={
                        "documents_used": documents_used.value,
                        "evidence": "yes" if evidence_document_id else "no",
                    },
                )
            )
        return Submitted(app, warnings)

    async def sync_draft(self, user_id: UUID, posting_id: UUID, draft_status: str) -> None:
        """Builder listener: follow the draft's status (never past submission). Idempotent."""
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            app = await repo.for_posting(posting_id, lock=True)
            if app is None:
                if draft_status in ("discarded", "failed"):
                    return
                app = await self._create(tx, user_id, posting_id, Actor.USER)
            for dst in draft_path(app.status, draft_status):
                move = plan_move(app, dst, Actor.BUILDER)
                await self._apply(tx, app, move, None)

    async def on_draft_status(self, user_id: UUID, posting_id: UUID, draft_status: str) -> None:
        """Called after the builder commits. A failure here never undoes the builder's work."""
        try:
            await self.sync_draft(user_id, posting_id, draft_status)
        except Exception:
            log.exception("tracking_sync_failed", posting_id=str(posting_id), status=draft_status)

    async def _apply(
        self, tx: Tx, app: Application, move: Move, close_reason: CloseReason | None
    ) -> None:
        now = self.clock()
        apply_move(app, move, now, close_reason)
        repo = self.repo(tx)
        await repo.save(app)
        await repo.add_event(
            Event(
                uuid7(),
                app.user_id,
                app.id,
                move.src,
                move.dst,
                move.actor,
                move.forced,
                move.reason,
                now,
            )
        )
        await self.events(tx).publish(app.user_id, EVENT, _payload(app))

    async def _load(self, tx: Tx, app_id: UUID, *, lock: bool = False) -> Application:
        app = await self.repo(tx).get(app_id, lock=lock)
        if app is None:
            raise NotFoundError("Application not found", code="APPLICATION_NOT_FOUND")
        return app

    async def history(self, user_id: UUID, app_id: UUID) -> list[Event]:
        async with self.tx(user_id) as tx:
            await self._load(tx, app_id)
            return await self.repo(tx).events(app_id)

    # ----- interviews -------------------------------------------------------------------------

    async def add_interview(
        self,
        user_id: UUID,
        app_id: UUID,
        *,
        scheduled_at: datetime,
        kind: InterviewKind,
        duration_minutes: int | None = None,
        location: str | None = None,
        interviewers: list[dict[str, Any]] | None = None,
        notes: str | None = None,
    ) -> tuple[Interview, Application]:
        now = self.clock()
        async with self.tx(user_id) as tx:
            app = await self._load(tx, app_id, lock=True)
            if app.status is Status.CLOSED:
                raise ConflictError(
                    "This application is closed. Reopen it before adding an interview.",
                    code="APPLICATION_CLOSED",
                )
            interview = Interview(
                id=uuid7(),
                user_id=user_id,
                application_id=app_id,
                scheduled_at=scheduled_at,
                kind=kind,
                outcome=InterviewOutcome.PENDING,
                created_at=now,
                updated_at=now,
                duration_minutes=duration_minutes,
                location=location,
                interviewers=interviewers or [],
                notes=notes,
            )
            await self.repo(tx).add_interview(interview)
            # An interview is a response: a submitted application moves on by itself.
            if app.status is Status.SUBMITTED:
                move = plan_move(app, Status.INTERVIEW, Actor.USER, reason="Interview added")
                await self._apply(tx, app, move, None)
        return interview, app

    async def update_interview(
        self, user_id: UUID, interview_id: UUID, changes: dict[str, Any]
    ) -> Interview:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            interview = await repo.get_interview(interview_id)
            if interview is None:
                raise NotFoundError("Interview not found", code="INTERVIEW_NOT_FOUND")
            for name, value in changes.items():
                setattr(interview, name, value)
            interview.updated_at = self.clock()
            await repo.save_interview(interview)
        return interview

    async def delete_interview(self, user_id: UUID, interview_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            if not await self.repo(tx).delete_interview(interview_id):
                raise NotFoundError("Interview not found", code="INTERVIEW_NOT_FOUND")

    async def interviews(self, user_id: UUID, app_id: UUID) -> list[Interview]:
        async with self.tx(user_id) as tx:
            await self._load(tx, app_id)
            return await self.repo(tx).interviews(app_id)

    async def upcoming_interviews(self, user_id: UUID, limit: int = 20) -> list[Interview]:
        after = self.clock() - timedelta(hours=2)
        async with self.tx(user_id) as tx:
            items = await self.repo(tx).interviews(None, after=after, limit=limit)
        return [i for i in items if i.outcome is InterviewOutcome.PENDING]

    # ----- notes ------------------------------------------------------------------------------

    async def add_note(self, user_id: UUID, app_id: UUID, body: str) -> Note:
        now = self.clock()
        async with self.tx(user_id) as tx:
            await self._load(tx, app_id)
            note = Note(uuid7(), user_id, app_id, body.strip(), now, now)
            await self.repo(tx).add_note(note)
        return note

    async def update_note(self, user_id: UUID, note_id: UUID, body: str) -> Note:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            note = await repo.get_note(note_id)
            if note is None:
                raise NotFoundError("Note not found", code="NOTE_NOT_FOUND")
            note.body, note.updated_at = body.strip(), self.clock()
            await repo.save_note(note)
        return note

    async def delete_note(self, user_id: UUID, note_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            if not await self.repo(tx).delete_note(note_id):
                raise NotFoundError("Note not found", code="NOTE_NOT_FOUND")

    async def notes(self, user_id: UUID, app_id: UUID) -> list[Note]:
        async with self.tx(user_id) as tx:
            await self._load(tx, app_id)
            return await self.repo(tx).notes(app_id)

    # ----- package and statistics -------------------------------------------------------------

    async def package(self, user_id: UUID, app_id: UUID) -> Package:
        app = await self.get(user_id, app_id)
        job = await self.jobs.job(user_id, app.posting_id)
        draft = await self.drafts.for_posting(user_id, app.posting_id)
        info = await self.applicant.info(user_id)
        method = detect_method(job.apply_url, job.sources)
        answers = prepared_answers(info.profile, info.preferences, info.languages)
        items = checklist(
            documents_approved=draft is not None and draft.status == "approved",
            answers=answers,
            has_apply_link=method.url is not None,
            submitted=app.submitted_at is not None,
        )
        return Package(app, job, method, INSTRUCTIONS[method.method], draft, answers, items)

    async def stats(self, user_id: UUID) -> Stats:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            apps = await repo.list_apps(None, 10_000)
            events = await repo.events(None)
        return compute([a.status for a in apps], events)


def _payload(app: Application) -> dict[str, Any]:
    return {
        "application_id": str(app.id),
        "job_id": str(app.posting_id),
        "status": app.status.value,
    }
