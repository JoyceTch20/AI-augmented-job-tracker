"""Mail connections, per user (row-level security scopes every query)."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.mail.domain.connections import Connection, ConnectionStatus, Provider, Sealed
from careerpilot.mail.infrastructure.models import MailConnectionRow


def _connection(r: MailConnectionRow) -> Connection:
    return Connection(
        id=r.id,
        user_id=r.user_id,
        provider=Provider(r.provider),
        status=ConnectionStatus(r.status),
        account_email=r.account_email,
        scopes=list(r.scopes),
        sealed=Sealed(bytes(r.token_ciphertext), bytes(r.wrapped_key), r.token_key_id),
        access_expires_at=r.access_expires_at,
        connected_at=r.connected_at,
        updated_at=r.updated_at,
        last_used_at=r.last_used_at,
        last_error=r.last_error,
    )


def _values(c: Connection) -> dict[str, object]:
    return {
        "id": c.id,
        "user_id": c.user_id,
        "provider": c.provider.value,
        "status": c.status.value,
        "account_email": c.account_email,
        "scopes": c.scopes,
        "token_ciphertext": c.sealed.ciphertext,
        "wrapped_key": c.sealed.wrapped_key,
        "token_key_id": c.sealed.key_id,
        "access_expires_at": c.access_expires_at,
        "connected_at": c.connected_at,
        "updated_at": c.updated_at,
        "last_used_at": c.last_used_at,
        "last_error": c.last_error,
    }


class SqlConnectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get(self, provider: Provider, *, lock: bool = False) -> Connection | None:
        stmt = select(MailConnectionRow).where(MailConnectionRow.provider == provider.value)
        if lock:
            stmt = stmt.with_for_update()
        row = (await self._s.execute(stmt)).scalar_one_or_none()
        return _connection(row) if row else None

    async def upsert(self, connection: Connection) -> None:
        """Reconnecting replaces the previous tokens (and mailbox) for this provider."""
        values = _values(connection)
        stmt = insert(MailConnectionRow).values(**values)
        update = {k: v for k, v in values.items() if k not in ("id", "user_id", "provider")}
        await self._s.execute(
            stmt.on_conflict_do_update(constraint="uq_mail_connections_provider", set_=update)
        )

    async def save(self, connection: Connection) -> None:
        row = await self._s.get(MailConnectionRow, connection.id)
        if row is None:
            return
        for key, value in _values(connection).items():
            setattr(row, key, value)
        await self._s.flush()

    async def delete(self, provider: Provider) -> bool:
        result = await self._s.execute(
            delete(MailConnectionRow).where(MailConnectionRow.provider == provider.value)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]
