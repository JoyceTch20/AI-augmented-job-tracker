"""Application tracking: status, history, interviews, notes, the package and statistics.

Nothing here applies or sends anything: "submitted" records what you did on the employer's site.
"""

from datetime import datetime
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.tracking.application.ports import DocInfo, DraftInfo, JobInfo
from careerpilot.tracking.application.services import TrackingService
from careerpilot.tracking.domain.applications import (
    OPEN_STATUSES,
    Actor,
    Application,
    ApplyMethod,
    CloseReason,
    DocumentsUsed,
    Event,
    Interview,
    InterviewKind,
    InterviewOutcome,
    Note,
    Status,
    allowed,
    user_moves,
)

router = APIRouter(tags=["tracking"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _svc(request: Request) -> TrackingService:
    return cast(TrackingService, request.app.state.tracking)


# --- schemas ---------------------------------------------------------------------------------


class JobRefOut(BaseModel):
    id: UUID
    title: str
    company: str
    location: str | None
    apply_url: str | None
    open: bool  # False: the posting is no longer listed where it was found


class DocOut(BaseModel):
    version_id: UUID
    number: int
    pdf_ready: bool
    pdf_sha256: str | None


class DraftRefOut(BaseModel):
    id: UUID
    status: str
    language: str
    template: str
    approved_at: datetime | None
    cv: DocOut | None
    letter: DocOut | None


class ApplicationOut(BaseModel):
    id: UUID
    job: JobRefOut
    status: Status
    close_reason: CloseReason | None
    created_at: datetime
    updated_at: datetime
    status_changed_at: datetime
    submitted_at: datetime | None
    documents_used: DocumentsUsed | None
    submitted_draft_id: UUID | None
    evidence_document_id: UUID | None
    submission_note: str | None
    next_moves: list[Status]  # what you can choose without forcing (submission excluded)
    can_submit: bool


class EventOut(BaseModel):
    id: UUID
    from_status: Status | None
    to_status: Status
    actor: Actor
    forced: bool
    reason: str | None
    created_at: datetime


class Interviewer(BaseModel):
    name: Name
    role: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None


class InterviewOut(BaseModel):
    id: UUID
    application_id: UUID
    scheduled_at: datetime
    duration_minutes: int | None
    kind: InterviewKind
    location: str | None
    interviewers: list[Interviewer]
    notes: str | None
    outcome: InterviewOutcome
    created_at: datetime
    updated_at: datetime


class NoteOut(BaseModel):
    id: UUID
    application_id: UUID
    body: str
    created_at: datetime
    updated_at: datetime


class ApplicationDetailOut(ApplicationOut):
    draft: DraftRefOut | None
    history: list[EventOut]
    interviews: list[InterviewOut]
    notes: list[NoteOut]


class TrackedOut(BaseModel):
    application: ApplicationOut
    created: bool


class StatusIn(BaseModel):
    status: Status
    reason: Reason | None = None
    force: bool = False  # move outside the allowed transitions; needs a reason
    close_reason: CloseReason | None = None


class SubmissionIn(BaseModel):
    submitted_at: AwareDatetime | None = None  # default: now
    documents_used: DocumentsUsed
    evidence_document_id: UUID | None = None  # a file uploaded with kind "evidence"
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class SubmittedOut(BaseModel):
    application: ApplicationOut
    warnings: list[str]


class InterviewIn(BaseModel):
    scheduled_at: AwareDatetime
    kind: InterviewKind
    duration_minutes: Annotated[int, Field(ge=5, le=600)] | None = None
    location: ShortText | None = None
    interviewers: Annotated[list[Interviewer], Field(max_length=20)] = []
    notes: Text | None = None


class InterviewPatchIn(BaseModel):
    scheduled_at: AwareDatetime | None = None
    kind: InterviewKind | None = None
    duration_minutes: Annotated[int, Field(ge=5, le=600)] | None = None
    location: ShortText | None = None
    interviewers: Annotated[list[Interviewer], Field(max_length=20)] | None = None
    notes: Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)] | None = None
    outcome: InterviewOutcome | None = None


class NoteIn(BaseModel):
    body: Text


class MethodOut(BaseModel):
    method: ApplyMethod
    url: str | None
    reason: str


class AnswerOut(BaseModel):
    key: str
    label: str
    value: str | None  # null: not set in your profile (never guessed)
    source: str


class CheckOut(BaseModel):
    key: str
    label: str
    done: bool


class PackageOut(BaseModel):
    application: ApplicationOut
    method: MethodOut
    instructions: list[str]
    draft: DraftRefOut | None
    answers: list[AnswerOut]
    checklist: list[CheckOut]


class StageCountOut(BaseModel):
    status: Status
    count: int


class StageTimeOut(BaseModel):
    status: Status
    median_days: float
    samples: int


class StatsOut(BaseModel):
    total: int
    open: int
    by_status: list[StageCountOut]
    funnel: list[StageCountOut]  # applications that reached each stage
    submitted: int
    responded: int  # submitted ones that got an interview, an offer or a rejection
    response_rate: float | None  # responded / submitted; null when nothing was submitted
    time_in_stage: list[StageTimeOut]


class UpcomingOut(BaseModel):
    interview: InterviewOut
    application_id: UUID
    job: JobRefOut


# --- mapping ---------------------------------------------------------------------------------


def _job(j: JobInfo) -> JobRefOut:
    return JobRefOut(
        id=j.id,
        title=j.title,
        company=j.company,
        location=j.location,
        apply_url=j.apply_url,
        open=j.open,
    )


def _doc(d: DocInfo | None) -> DocOut | None:
    if d is None:
        return None
    return DocOut(
        version_id=d.version_id, number=d.number, pdf_ready=d.pdf_ready, pdf_sha256=d.pdf_sha256
    )


def _draft(d: DraftInfo | None) -> DraftRefOut | None:
    if d is None:
        return None
    return DraftRefOut(
        id=d.id,
        status=d.status,
        language=d.language,
        template=d.template,
        approved_at=d.approved_at,
        cv=_doc(d.cv),
        letter=_doc(d.letter),
    )


def _app(a: Application, job: JobInfo) -> dict[str, Any]:
    return {
        "id": a.id,
        "job": _job(job),
        "status": a.status,
        "close_reason": a.close_reason,
        "created_at": a.created_at,
        "updated_at": a.updated_at,
        "status_changed_at": a.status_changed_at,
        "submitted_at": a.submitted_at,
        "documents_used": a.documents_used,
        "submitted_draft_id": a.submitted_draft_id,
        "evidence_document_id": a.evidence_document_id,
        "submission_note": a.submission_note,
        "next_moves": user_moves(a.status),
        "can_submit": allowed(a.status, Status.SUBMITTED, Actor.USER),
    }


async def _app_out(svc: TrackingService, user_id: UUID, a: Application) -> ApplicationOut:
    return ApplicationOut.model_validate(_app(a, await svc.jobs.job(user_id, a.posting_id)))


def _event(e: Event) -> EventOut:
    return EventOut(
        id=e.id,
        from_status=e.from_status,
        to_status=e.to_status,
        actor=e.actor,
        forced=e.forced,
        reason=e.reason,
        created_at=e.created_at,
    )


def _interview(i: Interview) -> InterviewOut:
    return InterviewOut(
        id=i.id,
        application_id=i.application_id,
        scheduled_at=i.scheduled_at,
        duration_minutes=i.duration_minutes,
        kind=i.kind,
        location=i.location,
        interviewers=[Interviewer.model_validate(x) for x in i.interviewers],
        notes=i.notes,
        outcome=i.outcome,
        created_at=i.created_at,
        updated_at=i.updated_at,
    )


def _note(n: Note) -> NoteOut:
    return NoteOut(
        id=n.id,
        application_id=n.application_id,
        body=n.body,
        created_at=n.created_at,
        updated_at=n.updated_at,
    )


async def _detail(svc: TrackingService, user_id: UUID, app_id: UUID) -> ApplicationDetailOut:
    a = await svc.get(user_id, app_id)
    job = await svc.jobs.job(user_id, a.posting_id)
    draft = await svc.drafts.for_posting(user_id, a.posting_id)
    return ApplicationDetailOut.model_validate(
        _app(a, job)
        | {
            "draft": _draft(draft),
            "history": [_event(e) for e in await svc.history(user_id, app_id)],
            "interviews": [_interview(i) for i in await svc.interviews(user_id, app_id)],
            "notes": [_note(n) for n in await svc.notes(user_id, app_id)],
        }
    )


# --- routes ----------------------------------------------------------------------------------


@router.get("/applications/stats")
async def application_stats(request: Request, user: CurrentUser) -> StatsOut:
    """Counts, funnel, response rate and median time in each stage, from your status history."""
    s = await _svc(request).stats(user.user_id)
    return StatsOut(
        total=s.total,
        open=s.open,
        by_status=[StageCountOut(status=k, count=v) for k, v in s.by_status.items()],
        funnel=[StageCountOut(status=k, count=v) for k, v in s.funnel],
        submitted=s.submitted,
        responded=s.responded,
        response_rate=s.response_rate,
        time_in_stage=[
            StageTimeOut(status=t.status, median_days=t.median_days, samples=t.samples)
            for t in s.time_in_stage
        ],
    )


@router.get("/applications")
async def list_applications(
    request: Request,
    user: CurrentUser,
    status_: Annotated[list[Status] | None, Query(alias="status")] = None,
    open_only: Annotated[bool, Query(alias="open")] = False,
    job_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 200,
) -> list[ApplicationOut]:
    """Your applications, most recently changed first."""
    svc = _svc(request)
    if job_id is not None:
        found = await svc.for_posting(user.user_id, job_id)
        apps = [found] if found else []
    else:
        wanted = frozenset(status_) if status_ else (OPEN_STATUSES if open_only else None)
        apps = await svc.list_applications(user.user_id, wanted, limit)
    return [await _app_out(svc, user.user_id, a) for a in apps]


@router.post("/jobs/{job_id}/application")
async def track_job(
    request: Request, response: Response, user: CurrentUser, job_id: UUID
) -> TrackedOut:
    """Start tracking this job as an application (201), or return the existing one (200)."""
    svc = _svc(request)
    app, created = await svc.track(user.user_id, job_id)
    if created:
        response.status_code = status.HTTP_201_CREATED
    return TrackedOut(application=await _app_out(svc, user.user_id, app), created=created)


@router.get("/applications/{app_id}")
async def get_application(
    request: Request, user: CurrentUser, app_id: UUID
) -> ApplicationDetailOut:
    return await _detail(_svc(request), user.user_id, app_id)


@router.post("/applications/{app_id}/status")
async def change_status(
    request: Request, user: CurrentUser, app_id: UUID, body: StatusIn
) -> ApplicationDetailOut:
    """Move the application. Moves outside the table need `force` and a reason (logged).
    Use the submission endpoint to mark it as submitted."""
    svc = _svc(request)
    await svc.move(
        user.user_id,
        app_id,
        body.status,
        reason=body.reason,
        force=body.force,
        close_reason=body.close_reason,
    )
    return await _detail(svc, user.user_id, app_id)


@router.post("/applications/{app_id}/submission")
async def mark_submitted(
    request: Request, user: CurrentUser, app_id: UUID, body: SubmissionIn
) -> SubmittedOut:
    """Record that you applied (on the employer's site or by email), with optional proof."""
    svc = _svc(request)
    result = await svc.submit(
        user.user_id,
        app_id,
        submitted_at=body.submitted_at,
        documents_used=body.documents_used,
        evidence_document_id=body.evidence_document_id,
        note=body.note,
    )
    return SubmittedOut(
        application=await _app_out(svc, user.user_id, result.application),
        warnings=result.warnings,
    )


@router.get("/applications/{app_id}/package")
async def application_package(request: Request, user: CurrentUser, app_id: UUID) -> PackageOut:
    """Everything to apply by hand: method, documents, answers from your profile, checklist."""
    svc = _svc(request)
    p = await svc.package(user.user_id, app_id)
    return PackageOut(
        application=ApplicationOut.model_validate(_app(p.application, p.job)),
        method=MethodOut(method=p.method.method, url=p.method.url, reason=p.method.reason),
        instructions=p.instructions,
        draft=_draft(p.draft),
        answers=[
            AnswerOut(key=a.key, label=a.label, value=a.value, source=a.source) for a in p.answers
        ],
        checklist=[CheckOut(key=c.key, label=c.label, done=c.done) for c in p.checklist],
    )


@router.post("/applications/{app_id}/interviews", status_code=status.HTTP_201_CREATED)
async def add_interview(
    request: Request, user: CurrentUser, app_id: UUID, body: InterviewIn
) -> InterviewOut:
    """Add an interview. A submitted application moves to "interview" on its own."""
    interview, _ = await _svc(request).add_interview(
        user.user_id,
        app_id,
        scheduled_at=body.scheduled_at,
        kind=body.kind,
        duration_minutes=body.duration_minutes,
        location=body.location,
        interviewers=[i.model_dump() for i in body.interviewers],
        notes=body.notes,
    )
    return _interview(interview)


@router.get("/interviews/upcoming")
async def upcoming_interviews(request: Request, user: CurrentUser) -> list[UpcomingOut]:
    svc = _svc(request)
    out = []
    for i in await svc.upcoming_interviews(user.user_id):
        app = await svc.get(user.user_id, i.application_id)
        job = await svc.jobs.job(user.user_id, app.posting_id)
        out.append(UpcomingOut(interview=_interview(i), application_id=app.id, job=_job(job)))
    return out


@router.patch("/interviews/{interview_id}")
async def update_interview(
    request: Request, user: CurrentUser, interview_id: UUID, body: InterviewPatchIn
) -> InterviewOut:
    changes = body.model_dump(exclude_unset=True)
    if "interviewers" in changes and changes["interviewers"] is None:
        changes["interviewers"] = []
    for required in ("scheduled_at", "kind", "outcome"):
        if required in changes and changes[required] is None:
            del changes[required]
    return _interview(await _svc(request).update_interview(user.user_id, interview_id, changes))


@router.delete("/interviews/{interview_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_interview(request: Request, user: CurrentUser, interview_id: UUID) -> None:
    await _svc(request).delete_interview(user.user_id, interview_id)


@router.post("/applications/{app_id}/notes", status_code=status.HTTP_201_CREATED)
async def add_note(request: Request, user: CurrentUser, app_id: UUID, body: NoteIn) -> NoteOut:
    return _note(await _svc(request).add_note(user.user_id, app_id, body.body))


@router.patch("/notes/{note_id}")
async def update_note(request: Request, user: CurrentUser, note_id: UUID, body: NoteIn) -> NoteOut:
    return _note(await _svc(request).update_note(user.user_id, note_id, body.body))


@router.delete("/notes/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_note(request: Request, user: CurrentUser, note_id: UUID) -> None:
    await _svc(request).delete_note(user.user_id, note_id)
