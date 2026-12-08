"""AI extraction use cases: consent, budget, and turning a CV into fact suggestions.

Nothing the model returns becomes a fact: every item is checked against the CV's text (its
quote must be there), validated against the fact schemas, de-duplicated, and then proposed
as a suggestion the user accepts, edits or rejects.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import structlog

from careerpilot.documents.application.services import DocumentService
from careerpilot.documents.domain.documents import TextStatus
from careerpilot.documents.domain.files import DocumentKind
from careerpilot.extraction.application.ports import (
    EventPublisher,
    ExtractionRepository,
    ExtractorError,
    FactExtractor,
    JobQueue,
)
from careerpilot.extraction.domain.model import (
    ACTIVE,
    AGENT,
    CONSENT_NOTICE_VERSION,
    Candidate,
    ExtractionRun,
    ExtractionStatus,
    FailureReason,
    LlmCall,
    LlmUsage,
    identity_key,
    is_grounded,
)
from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.knowledge.application.services import KnowledgeService, NewSuggestion
from careerpilot.knowledge.domain.facts import FactKind, Origin, Provenance, parse_fields
from careerpilot.knowledge.domain.suggestions import SuggestionStatus
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    ValidationFailedError,
)
from careerpilot.shared.ids import uuid7

EXTRACT_CV_TASK = "extraction:cv"
PURPOSE = "cv_extraction"
STALE_AFTER = timedelta(minutes=30)
_PLACEHOLDER = "00000000-0000-0000-0000-000000000000"

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ExtractionRepos:
    runs: Callable[[Tx], ExtractionRepository]
    events: Callable[[Tx], EventPublisher]
    audit: Callable[[Tx], AuditLog]


@dataclass(frozen=True, slots=True)
class AiStatus:
    configured: bool
    model: str | None
    notice_version: str  # the notice the user must agree to now
    consent_granted_at: datetime | None  # None when there is no consent for this notice
    spent_microusd: int  # this calendar month (UTC)
    budget_microusd: int


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


@dataclass(slots=True)
class ExtractionService:
    tx: TxFactory
    repos: ExtractionRepos
    documents: DocumentService
    knowledge: KnowledgeService
    extractor: FactExtractor | None  # None: no API key configured
    queue: JobQueue
    monthly_budget_microusd: int
    clock: Clock = utcnow

    # --- consent and status -----------------------------------------------------------

    async def status(self, user_id: UUID) -> AiStatus:
        now = self.clock()
        async with self.tx(user_id) as tx:
            repo = self.repos.runs(tx)
            consent = await repo.consent(user_id)
            spent = await repo.spent_since(user_id, month_start(now))
        current = consent is not None and consent[1] == CONSENT_NOTICE_VERSION
        return AiStatus(
            configured=self.extractor is not None,
            model=self.extractor.model if self.extractor else None,
            notice_version=CONSENT_NOTICE_VERSION,
            consent_granted_at=consent[0] if consent and current else None,
            spent_microusd=spent,
            budget_microusd=self.monthly_budget_microusd,
        )

    async def grant_consent(self, user_id: UUID, notice_version: str) -> AiStatus:
        if notice_version != CONSENT_NOTICE_VERSION:
            raise ValidationFailedError(
                "The notice has changed; read it again before agreeing",
                code="CONSENT_NOTICE_OUTDATED",
            )
        async with self.tx(user_id) as tx:
            repo = self.repos.runs(tx)
            await repo.withdraw_consent(user_id)
            await repo.grant_consent(user_id, self.clock(), notice_version)
            await self._audit(
                tx,
                user_id,
                "user",
                "ai.consent_granted",
                "success",
                {"notice_version": notice_version},
            )
        return await self.status(user_id)

    async def withdraw_consent(self, user_id: UUID) -> AiStatus:
        async with self.tx(user_id) as tx:
            if await self.repos.runs(tx).withdraw_consent(user_id):
                await self._audit(tx, user_id, "user", "ai.consent_withdrawn", "success", {})
        return await self.status(user_id)

    # --- runs -------------------------------------------------------------------------

    async def list_runs(
        self, user_id: UUID, document_id: UUID | None = None, limit: int = 20
    ) -> list[ExtractionRun]:
        async with self.tx(user_id) as tx:
            return await self.repos.runs(tx).list_runs(document_id, limit)

    async def start(self, user_id: UUID, document_id: UUID) -> ExtractionRun:
        """Queue an extraction of the document's current version (one at a time per version)."""
        extractor = self._configured()
        view = await self.documents.get(user_id, document_id)
        if view.document.kind is not DocumentKind.CV:
            raise ValidationFailedError(
                "Facts can only be read from a CV", code="EXTRACTION_NOT_CV"
            )
        version = view.current
        if version is None or version.text_status is not TextStatus.DONE:
            raise ConflictError(
                "This file has no readable text yet. Wait for the check to finish, or upload "
                "a text-based PDF, DOCX or LaTeX file.",
                code="TEXT_NOT_READY",
            )
        now = self.clock()
        estimate = LlmUsage(
            model=extractor.model,
            input_tokens=(version.text_chars or 0) // 3 + 2_000,
            output_tokens=extractor.max_output_tokens,
        ).cost_microusd()
        async with self.tx(user_id) as tx:
            repo = self.repos.runs(tx)
            await self._ensure_consent(repo, user_id)
            await self._ensure_budget(repo, user_id, now, estimate)
            active = await repo.active_run(version.id)
            if active is not None and active.created_at > now - STALE_AFTER:
                return active  # already in flight: starting again is a no-op
            if active is not None:
                await self._finish(tx, active, ExtractionStatus.FAILED, error=FailureReason.STALE)
            run = ExtractionRun(
                id=uuid7(),
                user_id=user_id,
                document_id=document_id,
                version_id=version.id,
                status=ExtractionStatus.QUEUED,
                created_at=now,
            )
            if not await repo.add_run(run):
                raise ConflictError("An extraction is already running", code="EXTRACTION_ACTIVE")
            await self._event(tx, run)
            await self._audit(
                tx,
                user_id,
                "user",
                "extraction.requested",
                "success",
                {"document_id": str(document_id), "run_id": str(run.id)},
            )
        try:
            await self.queue.enqueue(EXTRACT_CV_TASK, user_id=str(user_id), run_id=str(run.id))
        except Exception:
            async with self.tx(user_id) as tx:
                await self._finish(tx, run, ExtractionStatus.FAILED, error=FailureReason.INTERNAL)
            raise
        return run

    async def run(self, user_id: UUID, run_id: UUID) -> ExtractionRun | None:
        """Worker step. Always leaves the run done or failed."""
        async with self.tx(user_id) as tx:
            run = await self.repos.runs(tx).get_run(run_id)
            if run is None or run.status is not ExtractionStatus.QUEUED:
                return run  # already handled (a duplicate delivery)
            run = replace(run, status=ExtractionStatus.RUNNING)
            await self.repos.runs(tx).save_run(run)
            await self._event(tx, run)
        try:
            return await self._run(run)
        except Exception:
            log.exception("extraction_failed", run_id=str(run.id))
            async with self.tx(user_id) as tx:
                return await self._finish(
                    tx, run, ExtractionStatus.FAILED, error=FailureReason.INTERNAL
                )

    async def _run(self, run: ExtractionRun) -> ExtractionRun:
        user_id = run.user_id
        if self.extractor is None:
            return await self._fail(run, FailureReason.NOT_CONFIGURED)
        extractor = self.extractor
        async with self.tx(user_id) as tx:
            repo = self.repos.runs(tx)
            try:  # consent may have been withdrawn, or the budget used, since it was queued
                await self._ensure_consent(repo, user_id)
                await self._ensure_budget(repo, user_id, self.clock(), 0)
            except DomainError as exc:
                reason = (
                    FailureReason.NO_CONSENT
                    if exc.code == "CONSENT_REQUIRED"
                    else FailureReason.BUDGET_EXCEEDED
                )
                return await self._finish(tx, run, ExtractionStatus.FAILED, error=reason)
        try:
            text = await self.documents.text(user_id, run.document_id, run.version_id)
        except DomainError:
            return await self._fail(run, FailureReason.TEXT_UNAVAILABLE)

        try:
            result = await extractor.extract(text)
        except ExtractorError as exc:
            usage = exc.usage or LlmUsage(model=extractor.model)
            call_id = await self._record_call(user_id, usage, exc.reason.value)
            return await self._fail(replace(run, llm_call_id=call_id), exc.reason)
        call_id = await self._record_call(user_id, result.usage, "ok")
        run = replace(run, llm_call_id=call_id)

        items, dropped = await self._plan(user_id, run, result.candidates, text)
        created = await self.knowledge.propose_many(user_id, items, actor=AGENT)
        async with self.tx(user_id) as tx:
            return await self._finish(
                tx, run, ExtractionStatus.DONE, proposed=len(created), dropped=dropped
            )

    # --- from candidates to suggestions -------------------------------------------------

    async def _plan(
        self, user_id: UUID, run: ExtractionRun, candidates: list[Candidate], text: str
    ) -> tuple[list[NewSuggestion], int]:
        """Keep grounded, valid, new items. Returns the suggestions and how many were dropped."""
        known: dict[tuple[str, ...], tuple[str, UUID]] = {}
        for fact in await self.knowledge.list_facts(user_id):
            key = identity_key(fact.kind, fact.fields.model_dump(mode="json"))
            if key:
                known[key] = ("fact", fact.id)
        for s in await self.knowledge.list_suggestions(user_id, SuggestionStatus.PENDING):
            key = identity_key(s.kind, s.proposed) if s.target_id is None else None
            if key:
                known.setdefault(key, ("suggestion", s.id))

        dropped = 0
        items: list[NewSuggestion] = []

        def screen(c: Candidate, data: dict[str, Any]) -> bool:
            nonlocal dropped
            if not is_grounded(c.quote, text):
                dropped += 1
                return False
            try:
                parse_fields(c.kind, data)
            except ValidationFailedError:
                dropped += 1
                return False
            return True

        def new(c: Candidate, data: dict[str, Any], **kw: Any) -> NewSuggestion:
            origin = Origin(
                Provenance.DOCUMENT_EXTRACTED,
                source_document_id=run.document_id,
                source_span={"quote": c.quote.strip(), "version_id": str(run.version_id)},
                confidence=min(max(c.confidence, 0.0), 1.0),
            )
            return NewSuggestion(c.kind, data, origin, "Found in your CV", **kw)

        for c in candidates:
            if c.kind is FactKind.ACHIEVEMENT:
                dropped += 1  # achievements only come under an experience
                continue
            data = dict(c.data)
            if not screen(c, data):
                dropped += len(c.children)
                continue
            key = identity_key(c.kind, data)
            existing = known.get(key) if key else None
            if key and existing is None:
                known[key] = ("new", run.id)

            children: list[tuple[Candidate, dict[str, Any]]] = []
            for child in c.children:
                if child.kind is not FactKind.ACHIEVEMENT:
                    dropped += 1
                    continue
                child_data = {**child.data, "experience_id": _PLACEHOLDER}
                if not screen(child, child_data):
                    continue
                child_key = identity_key(child.kind, child_data)
                if child_key and child_key in known:
                    continue
                if child_key:
                    known[child_key] = ("new", run.id)
                children.append((child, child.data))

            if existing is None:
                items.append(new(c, data, children=tuple(new(ch, d) for ch, d in children)))
            elif existing[0] == "fact" and c.kind is FactKind.EXPERIENCE:
                items += [new(ch, {**d, "experience_id": str(existing[1])}) for ch, d in children]
            elif existing[0] == "suggestion" and c.kind is FactKind.EXPERIENCE:
                items += [new(ch, d, parent_suggestion_id=existing[1]) for ch, d in children]
        return items, dropped

    # --- helpers ------------------------------------------------------------------------

    def _configured(self) -> FactExtractor:
        if self.extractor is None:
            raise ConflictError(
                "AI features are not set up on this server (no API key)",
                code="AI_NOT_CONFIGURED",
            )
        return self.extractor

    async def _ensure_consent(self, repo: ExtractionRepository, user_id: UUID) -> None:
        consent = await repo.consent(user_id)
        if consent is None or consent[1] != CONSENT_NOTICE_VERSION:
            raise ConflictError(
                "Agree to the AI notice before sending a document to the AI provider",
                code="CONSENT_REQUIRED",
            )

    async def _ensure_budget(
        self, repo: ExtractionRepository, user_id: UUID, now: datetime, estimate: int
    ) -> None:
        spent = await repo.spent_since(user_id, month_start(now))
        if spent + estimate > self.monthly_budget_microusd:
            raise ConflictError(
                "This month's AI budget is used up. It resets on the 1st.",
                code="AI_BUDGET_EXCEEDED",
            )

    async def _record_call(self, user_id: UUID, usage: LlmUsage, outcome: str) -> UUID:
        call = LlmCall(
            id=uuid7(),
            user_id=user_id,
            purpose=PURPOSE,
            usage=usage,
            outcome=outcome[:30],
            created_at=self.clock(),
        )
        async with self.tx(user_id) as tx:
            await self.repos.runs(tx).add_call(call)
        return call.id

    async def _fail(self, run: ExtractionRun, reason: FailureReason) -> ExtractionRun:
        async with self.tx(run.user_id) as tx:
            return await self._finish(tx, run, ExtractionStatus.FAILED, error=reason)

    async def _finish(
        self,
        tx: Tx,
        run: ExtractionRun,
        status: ExtractionStatus,
        *,
        error: FailureReason | None = None,
        proposed: int = 0,
        dropped: int = 0,
    ) -> ExtractionRun:
        if status in ACTIVE:
            raise ValueError("a finished run is done or failed")
        done = replace(
            run,
            status=status,
            error=error.value if error else None,
            proposed_count=proposed,
            dropped_count=dropped,
            finished_at=self.clock(),
        )
        await self.repos.runs(tx).save_run(done)
        await self._event(tx, done)
        await self._audit(
            tx,
            run.user_id,
            AGENT,
            "extraction.finished",
            "success" if status is ExtractionStatus.DONE else "failure",
            {
                "run_id": str(run.id),
                "document_id": str(run.document_id),
                "proposed": proposed,
                "dropped": dropped,
                "error": done.error,
            },
        )
        return done

    async def _event(self, tx: Tx, run: ExtractionRun) -> None:
        await self.repos.events(tx).publish(
            run.user_id,
            "extraction.status",
            {
                "run_id": str(run.id),
                "document_id": str(run.document_id),
                "status": run.status.value,
                "proposed_count": run.proposed_count,
                "error": run.error,
            },
        )

    async def _audit(
        self, tx: Tx, user_id: UUID, actor: str, action: str, outcome: str, data: dict[str, Any]
    ) -> None:
        await self.repos.audit(tx).append(
            AuditEntry(
                actor=actor,
                action=action,
                outcome=outcome,
                user_id=user_id,
                target_type="document" if "document_id" in data else "ai",
                target_id=data.get("document_id"),
                data=data,
            )
        )


def not_found_run() -> NotFoundError:
    return NotFoundError("Extraction not found", code="EXTRACTION_NOT_FOUND")
