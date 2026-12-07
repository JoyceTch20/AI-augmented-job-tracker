"""Postgres fixed-window counters. Keys are hashed by callers; no personal data is stored."""

import hashlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


def limit_key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


def window_start(now: datetime, window: timedelta) -> datetime:
    seconds = int(window.total_seconds())
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % seconds, tz=UTC)


class SqlRateLimitCounter:
    def __init__(self, session: AsyncSession, now: datetime | None = None) -> None:
        self._s = session
        self._now = now

    def _start(self, window: timedelta) -> datetime:
        return window_start(self._now or datetime.now(UTC), window)

    async def hit(self, key: str, window: timedelta) -> int:
        start = self._start(window)
        # Older windows of this key are dead weight: drop them as we go.
        await self._s.execute(
            text("delete from rate_limit_counters where key = :k and window_start < :ws"),
            {"k": key, "ws": start},
        )
        result = await self._s.execute(
            text(
                "insert into rate_limit_counters (key, window_start, count) values (:k, :ws, 1) "
                "on conflict (key, window_start) do update "
                "set count = rate_limit_counters.count + 1 returning count"
            ),
            {"k": key, "ws": start},
        )
        return int(result.scalar_one())

    async def count(self, key: str, window: timedelta) -> int:
        value = await self._s.scalar(
            text("select count from rate_limit_counters where key = :k and window_start = :ws"),
            {"k": key, "ws": self._start(window)},
        )
        return int(value or 0)

    async def reset(self, key: str) -> None:
        await self._s.execute(text("delete from rate_limit_counters where key = :k"), {"k": key})
