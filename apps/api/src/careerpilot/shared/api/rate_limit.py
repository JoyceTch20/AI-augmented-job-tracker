"""Per-client-IP rate limiting for unauthenticated endpoints (login, register)."""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import cast

from fastapi import Request

from careerpilot.settings import Settings
from careerpilot.shared.errors import TooManyRequestsError
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter, limit_key


def ip_rate_limit(scope: str) -> Callable[[Request], Awaitable[None]]:
    """Dependency enforcing `ip_<scope>_limit` per `ip_<scope>_window_minutes` from Settings."""

    async def check(request: Request) -> None:
        settings = cast(Settings, request.app.state.settings)
        limit = int(getattr(settings, f"ip_{scope}_limit"))
        window = timedelta(minutes=int(getattr(settings, f"ip_{scope}_window_minutes")))
        client_ip = request.client.host if request.client else "unknown"
        db = cast(Database, request.app.state.db)
        async with db.transaction() as tx:
            count = await SqlRateLimitCounter(tx.session).hit(
                limit_key("ip", scope, client_ip), window
            )
        if count > limit:
            raise TooManyRequestsError(
                "Too many requests from this address. Try again later.",
                code="RATE_LIMITED",
                retry_after=int(window.total_seconds()),
            )

    return check
