"""SQLAlchemy engine, declarative base and tenant-scoped transactions."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import MetaData, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class SqlTx:
    """Concrete `Tx`: wraps an AsyncSession inside an open transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def set_tenant(self, user_id: UUID) -> None:
        # set_config(..., is_local=true) == SET LOCAL, but accepts bind parameters.
        await self.session.execute(
            text("select set_config('app.user_id', :uid, true)"), {"uid": str(user_id)}
        )


class Database:
    def __init__(self, url: str) -> None:
        self.engine = create_async_engine(url, pool_pre_ping=True)
        self._sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    @asynccontextmanager
    async def transaction(self, user_id: UUID | None = None) -> AsyncIterator[SqlTx]:
        """Commit on success, roll back on exception. With `user_id`, RLS is scoped to that user."""
        async with self._sessionmaker() as session, session.begin():
            tx = SqlTx(session)
            if user_id is not None:
                await tx.set_tenant(user_id)
            yield tx

    async def ping(self) -> bool:
        async with self.engine.connect() as conn:
            value: int = (await conn.execute(text("select 1"))).scalar_one()
            return value == 1

    async def dispose(self) -> None:
        await self.engine.dispose()
