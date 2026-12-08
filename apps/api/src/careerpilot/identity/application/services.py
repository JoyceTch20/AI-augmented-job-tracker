"""Authentication use cases: register, login (password or OpenID Connect), sessions, re-auth."""

import base64
import hashlib
import hmac
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.identity.application.ports import (
    ExternalIdentityRepository,
    OidcProvider,
    PasswordHasher,
    SessionRepository,
    UserRepository,
)
from careerpilot.identity.domain.model import (
    ExternalIdentity,
    LockoutPolicy,
    OAuthFlow,
    Role,
    Session,
    SessionPolicy,
    SignInIntent,
    User,
    normalize_email,
    safe_next_path,
    validate_password,
)
from careerpilot.shared.application.rate_limits import RateLimitCounter
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    TooManyRequestsError,
    ValidationFailedError,
)
from careerpilot.shared.ids import uuid7


def _lockout_key(email: str) -> str:
    return hashlib.sha256(f"login_fail|{email}".encode()).hexdigest()


def pkce_challenge(code_verifier: str) -> str:
    """RFC 7636 S256: base64url(sha256(verifier)) without padding."""
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def hash_token(token: str) -> str:
    """Session/CSRF tokens are 256-bit random values: a fast hash is sufficient."""
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class IdentityRepos:
    users: Callable[[Tx], UserRepository]
    sessions: Callable[[Tx], SessionRepository]
    audit: Callable[[Tx], AuditLog]
    limits: Callable[[Tx], RateLimitCounter]
    identities: Callable[[Tx], ExternalIdentityRepository]


@dataclass(frozen=True, slots=True)
class IssuedSession:
    user: User
    token: str  # goes to the httpOnly cookie, never stored
    csrf_token: str  # readable by the web app, echoed in X-CSRF-Token
    session: Session


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    user_id: UUID
    email: str
    display_name: str
    locale: str
    role: Role
    session_id: UUID
    csrf_hash: str
    reauth_at: datetime | None = None


@dataclass(slots=True)
class AuthService:
    tx: TxFactory
    repos: IdentityRepos
    hasher: PasswordHasher
    policy: SessionPolicy
    lockout: LockoutPolicy = field(
        default_factory=lambda: LockoutPolicy(max_failures=5, window=timedelta(minutes=15))
    )
    clock: Clock = utcnow
    providers: Mapping[str, OidcProvider] = field(default_factory=dict)
    # A provider re-auth only counts if the user authenticated at the provider this recently
    # (checked when the provider reports auth_time).
    provider_reauth_max_age: timedelta = timedelta(minutes=5)

    async def register(
        self,
        email: str,
        password: str,
        display_name: str,
        locale: str = "fr",
        user_agent: str | None = None,
    ) -> IssuedSession:
        email = normalize_email(email)
        validate_password(password)
        password_hash = self.hasher.hash(password)
        async with self.tx() as tx:
            users = self.repos.users(tx)
            if await users.get_by_email(email) is not None:
                raise ConflictError("An account already exists for this email", code="EMAIL_TAKEN")
            user = User(
                id=uuid7(),
                email=email,
                display_name=display_name.strip() or email,
                locale=locale,
                role=Role.USER,
                password_hash=password_hash,
                created_at=self.clock(),
            )
            await users.add(user)
            await tx.set_tenant(user.id)
            issued = await self._issue(tx, user, user_agent)
            await self._audit(tx, user.id, "auth.register", "success")
        return issued

    async def login(
        self, email: str, password: str, user_agent: str | None = None
    ) -> IssuedSession:
        try:
            email = normalize_email(email)
        except Exception as exc:
            raise AuthenticationError("Invalid credentials", code="INVALID_CREDENTIALS") from exc
        lock_key = _lockout_key(email)
        issued: IssuedSession | None = None
        locked = False
        async with self.tx() as tx:
            limits = self.repos.limits(tx)
            if self.lockout.is_locked(await limits.count(lock_key, self.lockout.window)):
                # Checked before the password, so guessing during a lockout is pointless.
                locked = True
                await self._audit(tx, None, "auth.login", "locked")
            else:
                user = await self.repos.users(tx).get_by_email(email)
                if user is None or user.password_hash is None:
                    self.hasher.verify_dummy(password)  # equalise timing with the known-user path
                    await limits.hit(lock_key, self.lockout.window)
                    await self._audit(tx, None, "auth.login", "failure", {"reason": "unknown_user"})
                else:
                    await tx.set_tenant(user.id)
                    if self.hasher.verify(user.password_hash, password):
                        if self.hasher.needs_rehash(user.password_hash):
                            await self.repos.users(tx).update_password_hash(
                                user.id, self.hasher.hash(password)
                            )
                        await limits.reset(lock_key)
                        issued = await self._issue(tx, user, user_agent)
                        await self._audit(tx, user.id, "auth.login", "success")
                    else:
                        await limits.hit(lock_key, self.lockout.window)
                        await self._audit(
                            tx, user.id, "auth.login", "failure", {"reason": "bad_password"}
                        )
        # Raise only after commit so failed attempts stay counted and audited.
        if locked:
            raise TooManyRequestsError(
                "Too many failed attempts. Try again later.",
                code="LOGIN_TEMPORARILY_LOCKED",
                retry_after=int(self.lockout.window.total_seconds()),
            )
        if issued is None:
            raise AuthenticationError("Invalid credentials", code="INVALID_CREDENTIALS")
        return issued

    # --- OpenID Connect -------------------------------------------------------------------

    async def sign_in_methods(self, user_id: UUID) -> list[str]:
        """How this user can prove who they are: "password" and/or provider names."""
        async with self.tx(user_id) as tx:
            user = await self.repos.users(tx).get(user_id)
            providers = await self.repos.identities(tx).providers_for(user_id)
        has_password = user is not None and user.password_hash is not None
        return (["password"] if has_password else []) + providers

    def enabled_providers(self) -> list[str]:
        return sorted(self.providers)

    def begin_external(
        self, provider: str, intent: SignInIntent, next_path: str | None = None
    ) -> tuple[str, OAuthFlow]:
        """Authorization URL to redirect to, and the flow state the browser must keep."""
        idp = self._provider(provider)
        flow = OAuthFlow(
            provider=idp.name,
            state=secrets.token_urlsafe(32),
            nonce=secrets.token_urlsafe(32),
            code_verifier=secrets.token_urlsafe(48),
            intent=intent,
            next_path=safe_next_path(next_path),
        )
        url = idp.authorization_url(
            state=flow.state,
            nonce=flow.nonce,
            code_challenge=pkce_challenge(flow.code_verifier),
            reauth=intent is SignInIntent.REAUTH,
        )
        return url, flow

    async def complete_external_sign_in(
        self, flow: OAuthFlow, *, state: str, code: str, user_agent: str | None = None
    ) -> IssuedSession:
        """Sign in with a provider identity; creates the account on first use.

        Never links a provider identity to an existing account by email: whoever controls the
        provider account would take over the CareerPilot account. Linking needs the user to be
        signed in already (not built yet), so an email collision is refused.
        """
        identity = await self._redeem(flow, SignInIntent.LOGIN, state=state, code=code)
        if not identity.email_verified:
            raise AuthenticationError(
                "Your Google email address is not verified", code="EMAIL_NOT_VERIFIED"
            )
        email = normalize_email(identity.email)
        issued: IssuedSession | None = None
        refusal: str | None = None
        async with self.tx() as tx:
            users, links = self.repos.users(tx), self.repos.identities(tx)
            user_id = await links.find_user_id(identity.provider, identity.subject)
            if user_id is not None:
                user = await users.get(user_id)
                if user is None:
                    refusal = "ACCOUNT_UNAVAILABLE"
                    await self._audit(tx, None, "auth.login", "failure", {"reason": "deleted"})
                else:
                    await tx.set_tenant(user.id)
                    issued = await self._issue(tx, user, user_agent)
                    await self._audit(
                        tx, user.id, "auth.login", "success", {"provider": identity.provider}
                    )
            elif (existing := await users.get_by_email(email)) is not None:
                refusal = "ACCOUNT_EXISTS"
                await tx.set_tenant(existing.id)
                await self._audit(
                    tx,
                    existing.id,
                    "auth.login",
                    "failure",
                    {"provider": identity.provider, "reason": "email_belongs_to_other_account"},
                )
            else:
                now = self.clock()
                user = User(
                    id=uuid7(),
                    email=email,
                    display_name=identity.display_name.strip()[:200] or email,
                    locale="fr",
                    role=Role.USER,
                    password_hash=None,
                    created_at=now,
                    email_verified_at=now,
                )
                await users.add(user)
                await links.link(user.id, identity, now)
                await tx.set_tenant(user.id)
                issued = await self._issue(tx, user, user_agent)
                await self._audit(
                    tx, user.id, "auth.register", "success", {"provider": identity.provider}
                )
        if refusal == "ACCOUNT_EXISTS":
            raise ConflictError(
                "An account already exists for this email. Sign in with your password.",
                code="ACCOUNT_EXISTS",
            )
        if issued is None:
            raise AuthenticationError("This account is not available", code="ACCOUNT_UNAVAILABLE")
        return issued

    async def complete_external_reauth(
        self, flow: OAuthFlow, *, state: str, code: str, user_id: UUID, session_id: UUID
    ) -> None:
        """Re-auth through the provider: must come back as the identity linked to this user."""
        identity = await self._redeem(flow, SignInIntent.REAUTH, state=state, code=code)
        now = self.clock()
        fresh = identity.auth_time is None or now - identity.auth_time <= (
            self.provider_reauth_max_age
        )
        async with self.tx(user_id) as tx:
            linked = await self.repos.identities(tx).find_user_id(
                identity.provider, identity.subject
            )
            ok = linked == user_id and fresh
            if ok:
                await self.repos.sessions(tx).mark_reauth(session_id, now)
            reason = "ok" if ok else ("stale" if linked == user_id else "other_identity")
            await self._audit(
                tx,
                user_id,
                "auth.reauth",
                "success" if ok else "failure",
                {"provider": identity.provider, "reason": reason},
            )
        if not ok:
            raise AuthenticationError(
                "Please confirm with the Google account linked to CareerPilot",
                code="REAUTH_FAILED",
            )

    def _provider(self, name: str) -> OidcProvider:
        idp = self.providers.get(name)
        if idp is None:
            raise NotFoundError("This sign-in method is not enabled", code="PROVIDER_NOT_ENABLED")
        return idp

    async def _redeem(
        self, flow: OAuthFlow, intent: SignInIntent, *, state: str, code: str
    ) -> ExternalIdentity:
        if flow.intent is not intent or not hmac.compare_digest(flow.state, state):
            raise AuthenticationError(
                "Sign-in could not be verified. Please try again.", code="OAUTH_STATE_MISMATCH"
            )
        idp = self._provider(flow.provider)
        return await idp.exchange(code=code, code_verifier=flow.code_verifier, nonce=flow.nonce)

    # --- password re-auth and sessions -------------------------------------------------

    async def reauthenticate(self, user_id: UUID, session_id: UUID, password: str) -> None:
        """Confirm the password again before sensitive changes (marks the session)."""
        ok = False
        async with self.tx(user_id) as tx:
            user = await self.repos.users(tx).get(user_id)
            if user is not None and user.password_hash is not None:
                ok = self.hasher.verify(user.password_hash, password)
            if ok:
                await self.repos.sessions(tx).mark_reauth(session_id, self.clock())
            await self._audit(tx, user_id, "auth.reauth", "success" if ok else "failure")
        if not ok:
            raise AuthenticationError("Password is incorrect", code="INVALID_CREDENTIALS")

    async def list_sessions(self, user_id: UUID) -> list[Session]:
        async with self.tx(user_id) as tx:
            return await self.repos.sessions(tx).list_active(user_id, self.clock())

    async def revoke_session(self, user_id: UUID, session_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            if not await self.repos.sessions(tx).revoke_for_user(user_id, session_id, self.clock()):
                raise NotFoundError("Session not found")
            await self._audit(tx, user_id, "auth.session_revoked", "success")

    async def revoke_other_sessions(self, user_id: UUID, current_session_id: UUID) -> int:
        async with self.tx(user_id) as tx:
            count = await self.repos.sessions(tx).revoke_all_except(
                user_id, current_session_id, self.clock()
            )
            await self._audit(
                tx, user_id, "auth.other_sessions_revoked", "success", {"count": str(count)}
            )
        return count

    async def close_account(self, user_id: UUID, confirm_email: str) -> None:
        """Mark the account deleted and end every session (the purge follows, ADR-0016)."""
        now = self.clock()
        async with self.tx(user_id) as tx:
            users = self.repos.users(tx)
            user = await users.get(user_id)
            if user is None:
                raise NotFoundError("Account not found")
            if confirm_email.strip().lower() != user.email:
                raise ValidationFailedError(
                    "Type your account's email address to confirm",
                    code="CONFIRMATION_MISMATCH",
                    errors=[{"loc": ["body", "confirm_email"], "msg": "mismatch", "type": "value"}],
                )
            await users.mark_deleted(user_id, now)
            count = await self.repos.sessions(tx).revoke_all_except(user_id, None, now)
            await self._audit(tx, user_id, "account.closed", "success", {"sessions": str(count)})

    async def logout(self, user_id: UUID, session_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            await self.repos.sessions(tx).revoke(session_id, self.clock())
            await self._audit(tx, user_id, "auth.logout", "success")

    async def resolve(self, token: str) -> AuthenticatedUser | None:
        now = self.clock()
        async with self.tx() as tx:
            session = await self.repos.sessions(tx).get_by_token_hash(hash_token(token))
            if session is None or not session.is_active(now):
                return None
            user = await self.repos.users(tx).get(session.user_id)
            if user is None:
                return None
            if self.policy.needs_touch(session, now):
                await self.repos.sessions(tx).touch(
                    session.id, now, self.policy.slide(session, now)
                )
        return AuthenticatedUser(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            locale=user.locale,
            role=user.role,
            session_id=session.id,
            csrf_hash=session.csrf_hash,
            reauth_at=session.reauth_at,
        )

    async def _issue(self, tx: Tx, user: User, user_agent: str | None = None) -> IssuedSession:
        now = self.clock()
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        idle, absolute = self.policy.new_expiries(now)
        session = Session(
            id=uuid7(),
            user_id=user.id,
            token_hash=hash_token(token),
            csrf_hash=hash_token(csrf),
            created_at=now,
            last_seen_at=now,
            idle_expires_at=idle,
            absolute_expires_at=absolute,
            user_agent=(user_agent or "")[:200] or None,
        )
        await self.repos.sessions(tx).add(session)
        return IssuedSession(user=user, token=token, csrf_token=csrf, session=session)

    async def _audit(
        self,
        tx: Tx,
        user_id: UUID | None,
        action: str,
        outcome: str,
        data: dict[str, str] | None = None,
    ) -> None:
        await self.repos.audit(tx).append(
            AuditEntry(
                actor="user", action=action, outcome=outcome, user_id=user_id, data=dict(data or {})
            )
        )
