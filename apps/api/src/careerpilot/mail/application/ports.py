"""What the mail module needs from infrastructure."""

from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from careerpilot.mail.domain.connections import Connection, Provider, Sealed
from careerpilot.shared.errors import DomainError


class ConnectionRepository(Protocol):
    async def get(self, provider: Provider, *, lock: bool = False) -> Connection | None: ...
    async def upsert(self, connection: Connection) -> None: ...
    async def save(self, connection: Connection) -> None: ...
    async def delete(self, provider: Provider) -> bool: ...


class TokenCipher(Protocol):
    @property
    def enabled(self) -> bool: ...
    def seal(self, user_id: UUID, provider: str, plaintext: bytes) -> Sealed: ...
    def open(self, user_id: UUID, provider: str, sealed: Sealed) -> bytes: ...


@dataclass(frozen=True, slots=True)
class Grant:
    """What Google returned for an authorization code."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(repr=False)
    expires_in: int | None
    scopes: list[str]
    email: str


@dataclass(frozen=True, slots=True)
class Refreshed:
    access_token: str = field(repr=False)
    expires_in: int | None


class OAuthClient(Protocol):
    def authorization_url(
        self, *, state: str, code_challenge: str, login_hint: str | None
    ) -> str: ...

    async def exchange(self, *, code: str, code_verifier: str) -> Grant: ...

    async def refresh(self, refresh_token: str) -> Refreshed:
        """Raise `TokenRevokedError` when Google refuses the refresh token."""
        ...

    async def revoke(self, token: str) -> None: ...


class MailApi(Protocol):
    async def create_draft(self, access_token: str, raw: bytes) -> str: ...
    async def send(self, access_token: str, raw: bytes) -> str: ...


class TokenRevokedError(Exception):
    """The refresh token no longer works: the user must reconnect."""


class AccessTokenRejectedError(Exception):
    """The mail API answered 401: refresh and retry once."""


class MailProviderError(DomainError):
    """Google answered with an error we cannot fix by retrying. The detail is safe to show."""

    code = "MAIL_PROVIDER_ERROR"
