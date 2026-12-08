"""Reading a user's rows for the export, and the purge call (ADR-0016)."""

from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.account.domain.datamap import EXPORTED, OWNER_COLUMN


class SqlDataReader:
    """Table names come only from the data map, never from a request."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def rows(self, table: str, owner_column: str, user_id: UUID) -> list[dict[str, Any]]:
        if table not in EXPORTED or owner_column != OWNER_COLUMN.get(table, "user_id"):
            raise ValueError(f"not an exported table: {table!r}")
        # One row per user in these; the others have an id (uuid7 or identity: time ordered).
        single = table in ("profiles", "job_preferences", "match_settings", "ai_consents")
        order = owner_column if single else "id"
        result = await self._s.execute(
            # Identifiers come from the data map (checked above), never from input.
            text(f'select * from "{table}" where "{owner_column}" = :u order by "{order}"'),  # noqa: S608
            {"u": user_id},
        )
        return [dict(r) for r in result.mappings().all()]


class SqlPurger:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def purge(self, user_id: UUID) -> int:
        result = await self._s.execute(text("select purge_user(:u)"), {"u": user_id})
        return int(result.scalar_one())
