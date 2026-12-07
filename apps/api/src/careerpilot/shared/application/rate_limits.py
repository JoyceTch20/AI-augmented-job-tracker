"""Fixed-window counters used for rate limits and account lockout."""

from datetime import timedelta
from typing import Protocol


class RateLimitCounter(Protocol):
    async def hit(self, key: str, window: timedelta) -> int:
        """Increment the counter of the current window and return the new count."""
        ...

    async def count(self, key: str, window: timedelta) -> int: ...

    async def reset(self, key: str) -> None: ...
