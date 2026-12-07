import asyncio
import os

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

# Import models so autogenerate can see them.
import careerpilot.governance.infrastructure.models
import careerpilot.identity.infrastructure.models  # noqa: F401
from careerpilot.shared.infrastructure.db import Base

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("CP_MIGRATION_DATABASE_URL")
    if not url:
        raise RuntimeError("CP_MIGRATION_DATABASE_URL is not set")
    return url


def _run(connection) -> None:  # type: ignore[no-untyped-def]
    context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_async())
