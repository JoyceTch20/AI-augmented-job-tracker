"""Outreach messages, per user (row-level security scopes every query)."""

from dataclasses import fields
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.outreach.domain.messages import (
    Channel,
    Language,
    Message,
    MessageStatus,
    RecipientSource,
)
from careerpilot.outreach.infrastructure.models import OutreachMessageRow

_FIELDS = [f.name for f in fields(Message)]


def _message(r: OutreachMessageRow) -> Message:
    data = {n: getattr(r, n) for n in _FIELDS}
    data["channel"] = Channel(r.channel)
    data["language"] = Language(r.language)
    data["status"] = MessageStatus(r.status)
    data["recipient_source"] = RecipientSource(r.recipient_source) if r.recipient_source else None
    return Message(**data)


def _values(m: Message) -> dict[str, object]:
    values = {n: getattr(m, n) for n in _FIELDS}
    for key in ("channel", "language", "status", "recipient_source"):
        value = values[key]
        values[key] = value.value if value is not None else None
    return values


class SqlOutreachRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, message: Message) -> None:
        self._s.add(OutreachMessageRow(**_values(message)))
        await self._s.flush()

    async def get(self, message_id: UUID, *, lock: bool = False) -> Message | None:
        stmt = select(OutreachMessageRow).where(OutreachMessageRow.id == message_id)
        if lock:
            stmt = stmt.with_for_update()
        row = (await self._s.execute(stmt)).scalar_one_or_none()
        return _message(row) if row else None

    async def for_approval(self, approval_id: UUID, *, lock: bool = False) -> Message | None:
        stmt = select(OutreachMessageRow).where(OutreachMessageRow.approval_id == approval_id)
        if lock:
            stmt = stmt.with_for_update()
        row = (await self._s.execute(stmt.limit(1))).scalar_one_or_none()
        return _message(row) if row else None

    async def list_messages(self, application_id: UUID | None, limit: int) -> list[Message]:
        stmt = select(OutreachMessageRow).order_by(OutreachMessageRow.created_at.desc())
        if application_id is not None:
            stmt = stmt.where(OutreachMessageRow.application_id == application_id)
        rows = (await self._s.execute(stmt.limit(limit))).scalars().all()
        return [_message(r) for r in rows]

    async def save(self, message: Message) -> None:
        row = await self._s.get(OutreachMessageRow, message.id)
        if row is None:
            return
        for key, value in _values(message).items():
            setattr(row, key, value)
        await self._s.flush()

    async def delete(self, message_id: UUID) -> bool:
        result = await self._s.execute(
            delete(OutreachMessageRow).where(OutreachMessageRow.id == message_id)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def sends_since(self, since: datetime) -> int:
        """Emails sent through Gmail, plus those approved and on their way."""
        stmt = select(func.count()).where(
            (
                (OutreachMessageRow.status == MessageStatus.SENT.value)
                & (OutreachMessageRow.sent_at >= since)
            )
            | (OutreachMessageRow.status == MessageStatus.SENDING.value)
        )
        return int((await self._s.execute(stmt)).scalar_one())
