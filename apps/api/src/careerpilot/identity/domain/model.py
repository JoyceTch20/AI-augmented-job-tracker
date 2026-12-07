"""Identity domain: users, sessions and the rules around them."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

from careerpilot.shared.errors import ValidationFailedError

PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_LENGTH = 1024  # bound the hashing cost of hostile inputs


class Role(StrEnum):
    USER = "user"
    ADMIN = "admin"


@dataclass(frozen=True, slots=True)
class User:
    id: UUID
    email: str
    display_name: str
    locale: str
    role: Role
    password_hash: str | None
    created_at: datetime
    email_verified_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Session:
    id: UUID
    user_id: UUID
    token_hash: str
    csrf_hash: str
    created_at: datetime
    last_seen_at: datetime
    idle_expires_at: datetime
    absolute_expires_at: datetime
    revoked_at: datetime | None = None
    reauth_at: datetime | None = None
    user_agent: str | None = None

    def is_active(self, now: datetime) -> bool:
        return (
            self.revoked_at is None
            and now < self.idle_expires_at
            and now < self.absolute_expires_at
        )


@dataclass(frozen=True, slots=True)
class SessionPolicy:
    idle: timedelta
    absolute: timedelta
    touch_interval: timedelta = timedelta(minutes=5)

    def new_expiries(self, now: datetime) -> tuple[datetime, datetime]:
        return now + self.idle, now + self.absolute

    def needs_touch(self, session: Session, now: datetime) -> bool:
        return now - session.last_seen_at >= self.touch_interval

    def slide(self, session: Session, now: datetime) -> datetime:
        """New idle expiry, never beyond the absolute expiry."""
        return min(now + self.idle, session.absolute_expires_at)


def normalize_email(raw: str) -> str:
    email = raw.strip().lower()
    if "@" not in email or len(email) > 320:
        raise ValidationFailedError("Invalid email address", code="INVALID_EMAIL")
    return email


def validate_password(password: str) -> None:
    if len(password) < PASSWORD_MIN_LENGTH:
        raise ValidationFailedError(
            f"Password must be at least {PASSWORD_MIN_LENGTH} characters", code="WEAK_PASSWORD"
        )
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValidationFailedError("Password is too long", code="WEAK_PASSWORD")


@dataclass(frozen=True, slots=True)
class LockoutPolicy:
    """Too many failed logins for one email within `window` lock it until the window ends.

    Applied to every submitted email, existing or not, so a lockout reveals nothing.
    """

    max_failures: int
    window: timedelta

    def is_locked(self, failures: int) -> bool:
        return failures >= self.max_failures


class SignInIntent(StrEnum):
    LOGIN = "login"  # sign in, or create an account on first use
    REAUTH = "reauth"  # confirm identity again before a sensitive change


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    """An identity asserted by an OpenID Connect provider, after its ID token was verified."""

    provider: str
    subject: str  # stable provider user id ("sub"); emails can change hands, subjects do not
    email: str
    email_verified: bool
    display_name: str
    auth_time: datetime | None = None  # when the user last actively authenticated, if given


@dataclass(frozen=True, slots=True)
class OAuthFlow:
    """What the browser carries between the redirect to the provider and the callback."""

    provider: str
    state: str  # binds the callback to this browser (login CSRF protection)
    nonce: str  # binds the ID token to this flow (replay protection)
    code_verifier: str  # PKCE
    intent: SignInIntent
    next_path: str


DEFAULT_NEXT_PATH = "/dashboard"
_SAFE_PATH = re.compile(r"/[A-Za-z0-9/_\-]{0,200}")  # no scheme, host, query or "\\"


def safe_next_path(raw: str | None) -> str:
    """Only same-site absolute paths, so the callback can never become an open redirect."""
    if raw and _SAFE_PATH.fullmatch(raw) and "//" not in raw:
        return raw
    return DEFAULT_NEXT_PATH
