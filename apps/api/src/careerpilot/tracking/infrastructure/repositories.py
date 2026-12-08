"""Applications, events, interviews and notes, per user (row-level security scopes every query)."""

from dataclasses import asdict, fields
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.tracking.domain.applications import (
    Actor,
    Application,
    CloseReason,
    DocumentsUsed,
    Event,
    Interview,
    InterviewKind,
    InterviewOutcome,
    Note,
    Status,
)
from careerpilot.tracking.infrastructure.models import (
    ApplicationEventRow,
    ApplicationRow,
    InterviewRow,
    NoteRow,
)

_APP_FIELDS = [f.name for f in fields(Application)]
_INTERVIEW_FIELDS = [f.name for f in fields(Interview)]


def _app(r: ApplicationRow) -> Application:
    data = {n: getattr(r, n) for n in _APP_FIELDS}
    data["status"] = Status(r.status)
    data["close_reason"] = CloseReason(r.close_reason) if r.close_reason else None
    data["documents_used"] = DocumentsUsed(r.documents_used) if r.documents_used else None
    return Application(**data)


def _event(r: ApplicationEventRow) -> Event:
    return Event(
        id=r.id,
        user_id=r.user_id,
        application_id=r.application_id,
        from_status=Status(r.from_status) if r.from_status else None,
        to_status=Status(r.to_status),
        actor=Actor(r.actor),
        forced=r.forced,
        reason=r.reason,
        created_at=r.created_at,
    )


def _interview(r: InterviewRow) -> Interview:
    data = {n: getattr(r, n) for n in _INTERVIEW_FIELDS}
    data["kind"] = InterviewKind(r.kind)
    data["outcome"] = InterviewOutcome(r.outcome)
    data["interviewers"] = list(r.interviewers or [])
    return Interview(**data)


def _note(r: NoteRow) -> Note:
    return Note(
        id=r.id,
        user_id=r.user_id,
        application_id=r.application_id,
        body=r.body,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


class SqlTrackingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # --- applications ---
    async def add(self, app: Application) -> None:
        self._s.add(ApplicationRow(**asdict(app)))
        await self._s.flush()

    async def get(self, app_id: UUID, *, lock: bool = False) -> Application | None:
        stmt = select(ApplicationRow).where(ApplicationRow.id == app_id)
        if lock:
            stmt = stmt.with_for_update()
        row = await self._s.scalar(stmt)
        return _app(row) if row else None

    async def for_posting(self, posting_id: UUID, *, lock: bool = False) -> Application | None:
        stmt = select(ApplicationRow).where(ApplicationRow.posting_id == posting_id)
        if lock:
            stmt = stmt.with_for_update()
        row = await self._s.scalar(stmt)
        return _app(row) if row else None

    async def list_apps(self, statuses: frozenset[Status] | None, limit: int) -> list[Application]:
        stmt = select(ApplicationRow)
        if statuses:
            stmt = stmt.where(ApplicationRow.status.in_([s.value for s in statuses]))
        rows = await self._s.scalars(
            stmt.order_by(ApplicationRow.updated_at.desc(), ApplicationRow.id.desc()).limit(limit)
        )
        return [_app(r) for r in rows]

    async def save(self, app: Application) -> None:
        row = await self._s.get(ApplicationRow, app.id)
        if row is None:
            raise LookupError(app.id)
        for name, value in asdict(app).items():
            setattr(row, name, value)
        await self._s.flush()

    # --- events (append-only) ---
    async def add_event(self, event: Event) -> None:
        self._s.add(ApplicationEventRow(**asdict(event)))
        await self._s.flush()

    async def events(self, app_id: UUID | None) -> list[Event]:
        stmt = select(ApplicationEventRow)
        if app_id is not None:
            stmt = stmt.where(ApplicationEventRow.application_id == app_id)
        rows = await self._s.scalars(
            stmt.order_by(ApplicationEventRow.created_at, ApplicationEventRow.id)
        )
        return [_event(r) for r in rows]

    # --- interviews ---
    async def add_interview(self, interview: Interview) -> None:
        self._s.add(InterviewRow(**asdict(interview)))
        await self._s.flush()

    async def get_interview(self, interview_id: UUID) -> Interview | None:
        row = await self._s.get(InterviewRow, interview_id)
        return _interview(row) if row else None

    async def save_interview(self, interview: Interview) -> None:
        row = await self._s.get(InterviewRow, interview.id)
        if row is None:
            raise LookupError(interview.id)
        for name, value in asdict(interview).items():
            setattr(row, name, value)
        await self._s.flush()

    async def delete_interview(self, interview_id: UUID) -> bool:
        result = await self._s.execute(delete(InterviewRow).where(InterviewRow.id == interview_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def interviews(
        self, app_id: UUID | None, after: datetime | None = None, limit: int = 200
    ) -> list[Interview]:
        stmt = select(InterviewRow)
        if app_id is not None:
            stmt = stmt.where(InterviewRow.application_id == app_id)
        if after is not None:
            stmt = stmt.where(InterviewRow.scheduled_at >= after)
        rows = await self._s.scalars(
            stmt.order_by(InterviewRow.scheduled_at, InterviewRow.id).limit(limit)
        )
        return [_interview(r) for r in rows]

    # --- notes ---
    async def add_note(self, note: Note) -> None:
        self._s.add(NoteRow(**asdict(note)))
        await self._s.flush()

    async def get_note(self, note_id: UUID) -> Note | None:
        row = await self._s.get(NoteRow, note_id)
        return _note(row) if row else None

    async def save_note(self, note: Note) -> None:
        row = await self._s.get(NoteRow, note.id)
        if row is None:
            raise LookupError(note.id)
        row.body, row.updated_at = note.body, note.updated_at
        await self._s.flush()

    async def delete_note(self, note_id: UUID) -> bool:
        result = await self._s.execute(delete(NoteRow).where(NoteRow.id == note_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def notes(self, app_id: UUID) -> list[Note]:
        rows = await self._s.scalars(
            select(NoteRow)
            .where(NoteRow.application_id == app_id)
            .order_by(NoteRow.created_at, NoteRow.id)
        )
        return [_note(r) for r in rows]
