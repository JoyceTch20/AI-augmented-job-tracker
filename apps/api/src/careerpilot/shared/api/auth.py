"""Request authentication shared by all routers: session cookie + CSRF synchronizer token.

Identity provides the `Authenticator`; other modules only depend on `Principal`.
"""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol, cast
from uuid import UUID

import structlog
from fastapi import Request

from careerpilot.shared.errors import AuthenticationError, PermissionDeniedError

SESSION_COOKIE = "cp_session"
CSRF_COOKIE = "cp_csrf"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: UUID
    session_id: UUID
    email: str
    display_name: str
    locale: str
    role: str
    csrf_hash: str
    reauth_at: datetime | None = None


class Authenticator(Protocol):
    async def authenticate(self, session_token: str) -> Principal | None: ...


def pseudonymize(user_id: UUID) -> str:
    """Stable, non-reversible id for logs (no raw user ids in log lines)."""
    return hashlib.sha256(user_id.bytes).hexdigest()[:16]


async def current_principal(request: Request) -> Principal:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise AuthenticationError("Not signed in")
    authenticator = cast(Authenticator, request.app.state.authenticator)
    principal = await authenticator.authenticate(token)
    if principal is None:
        raise AuthenticationError("Session expired or revoked", code="SESSION_INVALID")
    if request.method not in SAFE_METHODS:
        header = request.headers.get(CSRF_HEADER, "")
        expected = principal.csrf_hash
        actual = hashlib.sha256(header.encode()).hexdigest()
        if not header or not hmac.compare_digest(actual, expected):
            raise PermissionDeniedError("Missing or invalid CSRF token", code="CSRF_FAILED")
    structlog.contextvars.bind_contextvars(user=pseudonymize(principal.user_id))
    return principal


def require_recent_auth(principal: Principal, window: timedelta) -> None:
    """Sensitive changes need the password re-entered recently (POST /auth/reauth)."""
    if principal.reauth_at is None or datetime.now(UTC) - principal.reauth_at > window:
        raise PermissionDeniedError(
            "Please confirm your password to make this change", code="REAUTH_REQUIRED"
        )
