"""Connect a Gmail mailbox, keep its tokens encrypted and fresh, and make the two calls we need.

Nothing here decides whether to send: outreach asks governance first, and only an approved
(or, for drafts, allowed) action reaches `create_draft` or `send`.
"""

import base64
import hashlib
import hmac
import json
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TypeVar
from uuid import UUID

from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.mail.application.ports import (
    AccessTokenRejectedError,
    ConnectionRepository,
    MailApi,
    OAuthClient,
    TokenCipher,
    TokenRevokedError,
)
from careerpilot.mail.domain.connections import (
    Connection,
    ConnectionStatus,
    Provider,
    Sealed,
    Tokens,
    missing_scopes,
)
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import ConflictError, DomainError, ValidationFailedError
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)
T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class ConnectFlow:
    """Kept in an HttpOnly cookie between the redirect to Google and the callback."""

    user_id: UUID
    state: str
    code_verifier: str


@dataclass(frozen=True, slots=True)
class ConnectionView:
    provider: Provider
    status: ConnectionStatus
    account_email: str
    connected_at: datetime
    last_used_at: datetime | None
    last_error: str | None


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _expiry(now: datetime, expires_in: int | None) -> datetime | None:
    return now + timedelta(seconds=expires_in) if expires_in else None


def _view(c: Connection) -> ConnectionView:
    return ConnectionView(
        provider=c.provider,
        status=c.status,
        account_email=c.account_email,
        connected_at=c.connected_at,
        last_used_at=c.last_used_at,
        last_error=c.last_error,
    )


def not_connected() -> DomainError:
    return ConflictError("Connect Gmail first", code="MAIL_NOT_CONNECTED")


@dataclass(slots=True)
class MailService:
    tx: TxFactory
    repo: Callable[[Tx], ConnectionRepository]
    audit: Callable[[Tx], AuditLog]
    cipher: TokenCipher
    oauth: OAuthClient | None  # None: no Google client configured
    api: MailApi
    clock: Clock = utcnow

    @property
    def enabled(self) -> bool:
        return self.oauth is not None and self.cipher.enabled

    def _oauth(self) -> OAuthClient:
        if self.oauth is None or not self.cipher.enabled:
            raise ConflictError("Gmail is not set up on this server", code="MAIL_NOT_CONFIGURED")
        return self.oauth

    # ----- connecting ---------------------------------------------------------------------

    def begin_connect(
        self, user_id: UUID, login_hint: str | None = None
    ) -> tuple[str, ConnectFlow]:
        oauth = self._oauth()
        flow = ConnectFlow(user_id, secrets.token_urlsafe(32), secrets.token_urlsafe(48))
        url = oauth.authorization_url(
            state=flow.state, code_challenge=_challenge(flow.code_verifier), login_hint=login_hint
        )
        return url, flow

    async def complete_connect(
        self, user_id: UUID, flow: ConnectFlow, *, state: str, code: str
    ) -> ConnectionView:
        oauth = self._oauth()
        if flow.user_id != user_id or not hmac.compare_digest(flow.state, state):
            raise ConflictError("The connection request did not match", code="OAUTH_STATE_MISMATCH")
        grant = await oauth.exchange(code=code, code_verifier=flow.code_verifier)
        if missing_scopes(grant.scopes):
            # The user unticked the Gmail box on Google's consent screen.
            await self._best_effort_revoke(oauth, grant.refresh_token or grant.access_token)
            raise ValidationFailedError(
                "Google did not grant access to create and send email", code="SCOPE_NOT_GRANTED"
            )
        if not grant.refresh_token:
            raise ValidationFailedError(
                "Google did not return a long-lived token. Try connecting again.",
                code="NO_REFRESH_TOKEN",
            )
        now = self.clock()
        tokens = Tokens(grant.access_token, grant.refresh_token, _expiry(now, grant.expires_in))
        connection = Connection(
            id=uuid7(),
            user_id=user_id,
            provider=Provider.GMAIL,
            status=ConnectionStatus.CONNECTED,
            account_email=grant.email,
            scopes=sorted(grant.scopes),
            sealed=self._seal(user_id, tokens),
            access_expires_at=tokens.access_expires_at,
            connected_at=now,
            updated_at=now,
        )
        async with self.tx(user_id) as tx:
            await self.repo(tx).upsert(connection)
            await self._audit(tx, user_id, "mail.connected", {"account": grant.email})
        return _view(connection)

    async def status(self, user_id: UUID) -> ConnectionView | None:
        async with self.tx(user_id) as tx:
            c = await self.repo(tx).get(Provider.GMAIL)
        return _view(c) if c else None

    async def is_connected(self, user_id: UUID) -> bool:
        async with self.tx(user_id) as tx:
            c = await self.repo(tx).get(Provider.GMAIL)
        return c is not None and c.usable

    async def account_email(self, user_id: UUID) -> str:
        async with self.tx(user_id) as tx:
            c = await self.repo(tx).get(Provider.GMAIL)
        if c is None or not c.usable:
            raise not_connected()
        return c.account_email

    async def disconnect(self, user_id: UUID, *, actor: str = "user") -> bool:
        """Revoke at Google (best effort), then delete the tokens."""
        async with self.tx(user_id) as tx:
            c = await self.repo(tx).get(Provider.GMAIL)
        if c is None:
            return False
        if self.oauth is not None and self.cipher.enabled:
            try:
                tokens = self._open(user_id, c)
                await self._best_effort_revoke(self.oauth, tokens.refresh_token)
            except Exception:  # a key problem must not keep the tokens alive
                log.exception("mail_revoke_decrypt_failed", user_id=str(user_id))
        async with self.tx(user_id) as tx:
            deleted = await self.repo(tx).delete(Provider.GMAIL)
            await self._audit(tx, user_id, "mail.disconnected", {}, actor=actor)
        return deleted

    # ----- the two calls ------------------------------------------------------------------

    async def create_draft(self, user_id: UUID, raw: bytes) -> str:
        return await self._call(user_id, lambda token: self.api.create_draft(token, raw))

    async def send(self, user_id: UUID, raw: bytes) -> str:
        return await self._call(user_id, lambda token: self.api.send(token, raw))

    async def _call(self, user_id: UUID, call: Callable[[str], Awaitable[T]]) -> T:
        token = await self._access_token(user_id, force_refresh=False)
        try:
            result = await call(token)
        except AccessTokenRejectedError:
            token = await self._access_token(user_id, force_refresh=True)
            result = await call(token)
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            c = await repo.get(Provider.GMAIL, lock=True)
            if c is not None:
                c.last_used_at, c.last_error = self.clock(), None
                await repo.save(c)
        return result

    async def _access_token(self, user_id: UUID, *, force_refresh: bool) -> str:
        oauth = self._oauth()
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            c = await repo.get(Provider.GMAIL, lock=True)
            if c is None or not c.usable:
                raise (
                    ConflictError("Reconnect Gmail", code="MAIL_RECONNECT_REQUIRED")
                    if c is not None and c.status is ConnectionStatus.EXPIRED
                    else not_connected()
                )
            tokens = self._open(user_id, c)
            now = self.clock()
            if tokens.fresh(now) and not force_refresh:
                return tokens.access_token
            try:
                refreshed = await oauth.refresh(tokens.refresh_token)
            except TokenRevokedError:
                c.status, c.last_error, c.updated_at = ConnectionStatus.EXPIRED, "REVOKED", now
                await repo.save(c)
                await self._audit(tx, user_id, "mail.expired", {}, actor="system")
                revoked = True
            else:
                revoked = False
                tokens = Tokens(
                    refreshed.access_token, tokens.refresh_token, _expiry(now, refreshed.expires_in)
                )
                c.sealed, c.access_expires_at, c.updated_at = (
                    self._seal(user_id, tokens),
                    tokens.access_expires_at,
                    now,
                )
                await repo.save(c)
        if revoked:
            raise ConflictError(
                "Gmail access was withdrawn. Reconnect Gmail.", code="MAIL_RECONNECT_REQUIRED"
            )
        return tokens.access_token

    # ----- internals ----------------------------------------------------------------------

    def _seal(self, user_id: UUID, tokens: Tokens) -> Sealed:
        payload = {
            "a": tokens.access_token,
            "r": tokens.refresh_token,
            "e": tokens.access_expires_at.isoformat() if tokens.access_expires_at else None,
        }
        return self.cipher.seal(user_id, Provider.GMAIL.value, json.dumps(payload).encode())

    def _open(self, user_id: UUID, c: Connection) -> Tokens:
        data = json.loads(self.cipher.open(user_id, c.provider.value, c.sealed))
        return Tokens(
            access_token=str(data["a"]),
            refresh_token=str(data["r"]),
            access_expires_at=datetime.fromisoformat(data["e"]) if data.get("e") else None,
        )

    async def _best_effort_revoke(self, oauth: OAuthClient, token: str | None) -> None:
        if not token:
            return
        try:
            await oauth.revoke(token)
        except Exception:
            log.warning("mail_revoke_failed")  # the token is deleted here regardless

    async def _audit(
        self, tx: Tx, user_id: UUID, action: str, data: dict[str, str], *, actor: str = "user"
    ) -> None:
        await self.audit(tx).append(
            AuditEntry(
                actor=actor,
                action=action,
                outcome="success",
                user_id=user_id,
                target_type="mail_connection",
                target_id=Provider.GMAIL.value,
                data=data,
            )
        )
