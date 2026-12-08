"""Drafts and their versions, per user (row-level security scopes every query)."""

from dataclasses import asdict, fields
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.builder.domain.drafts import (
    DocKind,
    Draft,
    DraftStatus,
    DraftVersion,
    RenderStatus,
)
from careerpilot.builder.infrastructure.models import DraftRow, DraftVersionRow

_DRAFT_FIELDS = [f.name for f in fields(Draft)]
_VERSION_FIELDS = [f.name for f in fields(DraftVersion)]


def _draft(r: DraftRow) -> Draft:
    data = {name: getattr(r, name) for name in _DRAFT_FIELDS}
    data["status"] = DraftStatus(r.status)
    return Draft(**data)


def _version(r: DraftVersionRow) -> DraftVersion:
    data = {name: getattr(r, name) for name in _VERSION_FIELDS}
    data["kind"] = DocKind(r.kind)
    data["render_status"] = RenderStatus(r.render_status)
    data["content"], data["validation"] = dict(r.content), dict(r.validation)
    data["pdf_checks"] = list(r.pdf_checks or [])
    return DraftVersion(**data)


def _row_values(obj: Draft | DraftVersion) -> dict[str, object]:
    return asdict(obj)  # enums are StrEnums: stored as their string value


class SqlDraftRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, draft: Draft) -> None:
        self._s.add(DraftRow(**_row_values(draft)))
        await self._s.flush()

    async def get(self, draft_id: UUID, *, lock: bool = False) -> Draft | None:
        stmt = select(DraftRow).where(DraftRow.id == draft_id)
        if lock:
            stmt = stmt.with_for_update()
        row = await self._s.scalar(stmt)
        return _draft(row) if row else None

    async def active_for(self, posting_id: UUID) -> Draft | None:
        row = await self._s.scalar(
            select(DraftRow).where(
                DraftRow.posting_id == posting_id, DraftRow.status != DraftStatus.DISCARDED.value
            )
        )
        return _draft(row) if row else None

    async def list_drafts(self, limit: int) -> list[Draft]:
        rows = await self._s.scalars(
            select(DraftRow)
            .where(DraftRow.status != DraftStatus.DISCARDED.value)
            .order_by(DraftRow.updated_at.desc(), DraftRow.id.desc())
            .limit(limit)
        )
        return [_draft(r) for r in rows]

    async def save(self, draft: Draft) -> None:
        values = _row_values(draft)
        values.pop("id")
        await self._s.execute(update(DraftRow).where(DraftRow.id == draft.id).values(**values))

    async def add_version(self, version: DraftVersion) -> None:
        self._s.add(DraftVersionRow(**_row_values(version)))
        await self._s.flush()

    async def get_version(self, version_id: UUID) -> DraftVersion | None:
        row = await self._s.scalar(select(DraftVersionRow).where(DraftVersionRow.id == version_id))
        return _version(row) if row else None

    async def latest(self, draft_id: UUID, kind: DocKind) -> DraftVersion | None:
        row = await self._s.scalar(
            select(DraftVersionRow)
            .where(DraftVersionRow.draft_id == draft_id, DraftVersionRow.kind == kind.value)
            .order_by(DraftVersionRow.number.desc())
            .limit(1)
        )
        return _version(row) if row else None

    async def versions(self, draft_id: UUID, kind: DocKind | None) -> list[DraftVersion]:
        stmt = select(DraftVersionRow).where(DraftVersionRow.draft_id == draft_id)
        if kind is not None:
            stmt = stmt.where(DraftVersionRow.kind == kind.value)
        rows = await self._s.scalars(
            stmt.order_by(DraftVersionRow.kind, DraftVersionRow.number.desc())
        )
        return [_version(r) for r in rows]

    async def next_number(self, draft_id: UUID, kind: DocKind) -> int:
        current = await self._s.scalar(
            select(func.max(DraftVersionRow.number)).where(
                DraftVersionRow.draft_id == draft_id, DraftVersionRow.kind == kind.value
            )
        )
        return int(current or 0) + 1

    async def save_version(self, version: DraftVersion) -> None:
        values = _row_values(version)
        values.pop("id")
        await self._s.execute(
            update(DraftVersionRow).where(DraftVersionRow.id == version.id).values(**values)
        )
