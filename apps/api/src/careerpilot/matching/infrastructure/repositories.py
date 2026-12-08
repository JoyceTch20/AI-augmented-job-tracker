"""Match results and the preset, per user (row-level security scopes every query)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.matching.application.ports import MatchRecord
from careerpilot.matching.infrastructure.models import MatchResultRow, MatchSettingsRow
from careerpilot.shared.ids import uuid7


def _record(r: MatchResultRow) -> MatchRecord:
    return MatchRecord(
        posting_id=r.posting_id,
        score=r.score,
        confidence=r.confidence,
        preset=r.preset,
        result=dict(r.result),
        profile_hash=r.profile_hash,
        posting_hash=r.posting_hash,
        updated_at=r.updated_at,
    )


class SqlMatchRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def _user_id(self) -> UUID:
        value = await self._s.scalar(select(func.app_current_user_id()))
        if value is None:  # pragma: no cover - services always bind a tenant
            raise RuntimeError("no tenant bound")
        return UUID(str(value))

    async def get(self, posting_id: UUID) -> MatchRecord | None:
        row = await self._s.scalar(
            select(MatchResultRow).where(MatchResultRow.posting_id == posting_id)
        )
        return _record(row) if row else None

    async def hashes(self) -> dict[UUID, tuple[str, str]]:
        rows = await self._s.execute(
            select(
                MatchResultRow.posting_id,
                MatchResultRow.profile_hash,
                MatchResultRow.posting_hash,
            )
        )
        return {pid: (profile, posting) for pid, profile, posting in rows.all()}

    async def save(self, records: list[MatchRecord]) -> None:
        user_id = await self._user_id()
        for r in records:
            stmt = insert(MatchResultRow).values(
                id=uuid7(),
                user_id=user_id,
                posting_id=r.posting_id,
                score=r.score,
                confidence=r.confidence,
                preset=r.preset,
                result=r.result,
                profile_hash=r.profile_hash,
                posting_hash=r.posting_hash,
                created_at=r.updated_at,
                updated_at=r.updated_at,
            )
            await self._s.execute(
                stmt.on_conflict_do_update(
                    constraint="uq_match_results_posting",
                    set_={
                        "score": stmt.excluded.score,
                        "confidence": stmt.excluded.confidence,
                        "preset": stmt.excluded.preset,
                        "result": stmt.excluded.result,
                        "profile_hash": stmt.excluded.profile_hash,
                        "posting_hash": stmt.excluded.posting_hash,
                        "updated_at": stmt.excluded.updated_at,
                    },
                )
            )

    async def get_preset(self) -> str | None:
        return await self._s.scalar(select(MatchSettingsRow.preset))

    async def set_preset(self, preset: str, now: datetime) -> None:
        stmt = insert(MatchSettingsRow).values(
            user_id=await self._user_id(), preset=preset, updated_at=now
        )
        await self._s.execute(
            stmt.on_conflict_do_update(
                index_elements=[MatchSettingsRow.user_id],
                set_={"preset": stmt.excluded.preset, "updated_at": stmt.excluded.updated_at},
            )
        )
