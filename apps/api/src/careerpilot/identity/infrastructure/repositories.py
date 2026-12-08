from datetime import datetime
from typing import cast
from uuid import UUID

import argon2
from sqlalchemy import insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.governance.infrastructure.repositories import SqlAuditLog
from careerpilot.identity.application.services import IdentityRepos
from careerpilot.identity.domain.model import ExternalIdentity, Role, Session, User
from careerpilot.identity.infrastructure.models import SessionRow, UserIdentityRow, UserRow
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.ids import uuid7
from careerpilot.shared.infrastructure.db import SqlTx
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter


def _to_user(r: UserRow) -> User:
    return User(
        id=r.id,
        email=r.email,
        display_name=r.display_name,
        locale=r.locale,
        role=Role(r.role),
        password_hash=r.password_hash,
        created_at=r.created_at,
        email_verified_at=r.email_verified_at,
    )


def _to_session(r: SessionRow) -> Session:
    return Session(
        id=r.id,
        user_id=r.user_id,
        token_hash=r.token_hash,
        csrf_hash=r.csrf_hash,
        created_at=r.created_at,
        last_seen_at=r.last_seen_at,
        idle_expires_at=r.idle_expires_at,
        absolute_expires_at=r.absolute_expires_at,
        revoked_at=r.revoked_at,
        reauth_at=r.reauth_at,
        user_agent=r.user_agent,
    )


class SqlUserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get_by_email(self, email: str) -> User | None:
        row = await self._s.scalar(
            select(UserRow).where(UserRow.email == email, UserRow.deleted_at.is_(None))
        )
        return _to_user(row) if row else None

    async def get(self, user_id: UUID) -> User | None:
        row = await self._s.scalar(
            select(UserRow).where(UserRow.id == user_id, UserRow.deleted_at.is_(None))
        )
        return _to_user(row) if row else None

    async def add(self, u: User) -> None:
        await self._s.execute(
            insert(UserRow).values(
                id=u.id,
                email=u.email,
                password_hash=u.password_hash,
                display_name=u.display_name,
                locale=u.locale,
                role=u.role.value,
                status="active",
                email_verified_at=u.email_verified_at,
                created_at=u.created_at,
                updated_at=u.created_at,
            )
        )

    async def update_password_hash(self, user_id: UUID, password_hash: str) -> None:
        await self._s.execute(
            update(UserRow).where(UserRow.id == user_id).values(password_hash=password_hash)
        )

    async def mark_deleted(self, user_id: UUID, now: datetime) -> bool:
        closed = await self._s.scalars(
            update(UserRow)
            .where(UserRow.id == user_id, UserRow.deleted_at.is_(None))
            .values(status="deleted", deleted_at=now, updated_at=now)
            .returning(UserRow.id)
        )
        return closed.first() is not None


class SqlSessionRepository:
    """`sessions` has no RLS: every user-facing query filters on user_id explicitly."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, s: Session) -> None:
        await self._s.execute(
            insert(SessionRow).values(
                id=s.id,
                user_id=s.user_id,
                token_hash=s.token_hash,
                csrf_hash=s.csrf_hash,
                created_at=s.created_at,
                last_seen_at=s.last_seen_at,
                idle_expires_at=s.idle_expires_at,
                absolute_expires_at=s.absolute_expires_at,
                user_agent=s.user_agent,
            )
        )

    async def get_by_token_hash(self, token_hash: str) -> Session | None:
        r = await self._s.scalar(select(SessionRow).where(SessionRow.token_hash == token_hash))
        return _to_session(r) if r else None

    async def touch(self, session_id: UUID, now: datetime, idle_expires_at: datetime) -> None:
        await self._s.execute(
            update(SessionRow)
            .where(SessionRow.id == session_id)
            .values(last_seen_at=now, idle_expires_at=idle_expires_at)
        )

    async def revoke(self, session_id: UUID, now: datetime) -> None:
        await self._s.execute(
            update(SessionRow).where(SessionRow.id == session_id).values(revoked_at=now)
        )

    async def list_active(self, user_id: UUID, now: datetime) -> list[Session]:
        rows = await self._s.scalars(
            select(SessionRow)
            .where(
                SessionRow.user_id == user_id,
                SessionRow.revoked_at.is_(None),
                SessionRow.idle_expires_at > now,
                SessionRow.absolute_expires_at > now,
            )
            .order_by(SessionRow.last_seen_at.desc())
        )
        return [_to_session(r) for r in rows.all()]

    async def revoke_for_user(self, user_id: UUID, session_id: UUID, now: datetime) -> bool:
        revoked = await self._s.scalars(
            update(SessionRow)
            .where(
                SessionRow.id == session_id,
                SessionRow.user_id == user_id,
                SessionRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
            .returning(SessionRow.id)
        )
        return revoked.first() is not None

    async def revoke_all_except(self, user_id: UUID, keep: UUID | None, now: datetime) -> int:
        revoked = await self._s.scalars(
            update(SessionRow)
            .where(
                SessionRow.user_id == user_id,
                SessionRow.id != keep if keep is not None else SessionRow.id.is_not(None),
                SessionRow.revoked_at.is_(None),
            )
            .values(revoked_at=now)
            .returning(SessionRow.id)
        )
        return len(revoked.all())

    async def mark_reauth(self, session_id: UUID, now: datetime) -> None:
        await self._s.execute(
            update(SessionRow).where(SessionRow.id == session_id).values(reauth_at=now)
        )


class SqlExternalIdentityRepository:
    """`user_identities` has no RLS (read before sign-in); queries are keyed explicitly."""

    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def find_user_id(self, provider: str, subject: str) -> UUID | None:
        return await self._s.scalar(
            select(UserIdentityRow.user_id).where(
                UserIdentityRow.provider == provider, UserIdentityRow.subject == subject
            )
        )

    async def providers_for(self, user_id: UUID) -> list[str]:
        rows = await self._s.scalars(
            select(UserIdentityRow.provider)
            .where(UserIdentityRow.user_id == user_id)
            .distinct()
            .order_by(UserIdentityRow.provider)
        )
        return list(rows.all())

    async def link(self, user_id: UUID, identity: ExternalIdentity, now: datetime) -> None:
        await self._s.execute(
            insert(UserIdentityRow).values(
                id=uuid7(),
                user_id=user_id,
                provider=identity.provider,
                subject=identity.subject,
                email_at_link=identity.email.lower(),
                created_at=now,
            )
        )


class Argon2Hasher:
    def __init__(self, hasher: argon2.PasswordHasher | None = None) -> None:
        self._ph = hasher or argon2.PasswordHasher()  # argon2id, library-recommended params
        self._dummy = self._ph.hash("careerpilot-timing-equaliser")

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._ph.verify(password_hash, password)
        except (argon2.exceptions.VerificationError, argon2.exceptions.InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        return self._ph.check_needs_rehash(password_hash)

    def verify_dummy(self, password: str) -> None:
        self.verify(self._dummy, password)


def _session(tx: Tx) -> AsyncSession:
    return cast(SqlTx, tx).session


SQL_IDENTITY_REPOS = IdentityRepos(
    users=lambda tx: SqlUserRepository(_session(tx)),
    sessions=lambda tx: SqlSessionRepository(_session(tx)),
    audit=lambda tx: SqlAuditLog(_session(tx)),
    limits=lambda tx: SqlRateLimitCounter(_session(tx)),
    identities=lambda tx: SqlExternalIdentityRepository(_session(tx)),
)
