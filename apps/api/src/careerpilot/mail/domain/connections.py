"""A mailbox connection: which account, which scopes, and its (encrypted) tokens.

Tokens appear here only as `Tokens`, which the service decrypts just before a call and never
returns to the API.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

GMAIL_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
REQUESTED_SCOPES = ("openid", "email", GMAIL_COMPOSE)
REQUIRED_SCOPES = frozenset({GMAIL_COMPOSE})
# Refresh a little before Google's expiry so a call never starts with a dying token.
EXPIRY_MARGIN = timedelta(seconds=60)


class Provider(StrEnum):
    GMAIL = "gmail"


class ConnectionStatus(StrEnum):
    CONNECTED = "connected"
    EXPIRED = "expired"  # Google refused the refresh token: reconnect


@dataclass(frozen=True, slots=True)
class Tokens:
    access_token: str
    refresh_token: str
    access_expires_at: datetime | None

    def __repr__(self) -> str:  # never print a token, even in a traceback
        return "Tokens(***)"

    def fresh(self, now: datetime) -> bool:
        return self.access_expires_at is not None and now + EXPIRY_MARGIN < self.access_expires_at


@dataclass(frozen=True, slots=True)
class Sealed:
    """Tokens encrypted with a data key, and the data key wrapped by a master key."""

    ciphertext: bytes = field(repr=False)
    wrapped_key: bytes = field(repr=False)
    key_id: str


@dataclass(slots=True)
class Connection:
    id: UUID
    user_id: UUID
    provider: Provider
    status: ConnectionStatus
    account_email: str
    scopes: list[str]
    sealed: Sealed
    access_expires_at: datetime | None
    connected_at: datetime
    updated_at: datetime
    last_used_at: datetime | None = None
    last_error: str | None = None

    @property
    def usable(self) -> bool:
        return self.status is ConnectionStatus.CONNECTED and set(self.scopes) >= REQUIRED_SCOPES


def missing_scopes(granted: list[str]) -> set[str]:
    return set(REQUIRED_SCOPES) - set(granted)
