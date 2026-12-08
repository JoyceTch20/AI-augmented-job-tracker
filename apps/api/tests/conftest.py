"""Test infrastructure.

Integration tests need a PostgreSQL superuser DSN in CP_TEST_ADMIN_DSN, e.g.
  postgresql://postgres:postgres@localhost:5432/postgres
A throwaway database is created per test session, migrated as the owner, and used through a
separate non-superuser role, so row-level security is really enforced.

Without the DSN, integration tests are skipped with a visible reason; CI sets CP_REQUIRE_DB=1
so that a missing database fails the run instead.
"""

import asyncio
import base64
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from procrastinate.testing import InMemoryConnector
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from careerpilot.bootstrap import Container, build_container
from careerpilot.identity.application.ports import OidcProvider
from careerpilot.main import create_app
from careerpilot.settings import Settings
from tests.fakes import FakeCompiler, FakeGmail, FakeJobWeb, FakeOidcProvider, FakeScanner

API_ROOT = Path(__file__).resolve().parents[1]
APP_ROLE = "careerpilot_app_test"
APP_PASSWORD = "app-test-password"  # local throwaway role


@dataclass(frozen=True)
class DbFixture:
    admin_dsn: str  # superuser, connected to the test database (for tampering/inspection)
    app_dsn: str  # non-superuser role, plain asyncpg DSN
    settings: Settings


def _asyncpg_dsn(sqlalchemy_url: str) -> str:
    return sqlalchemy_url.replace("postgresql+asyncpg://", "postgresql://", 1)


@pytest.fixture(scope="session")
def test_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[DbFixture]:
    admin_dsn = os.environ.get("CP_TEST_ADMIN_DSN")
    if not admin_dsn:
        if os.environ.get("CP_REQUIRE_DB") == "1":
            pytest.fail("CP_REQUIRE_DB=1 but CP_TEST_ADMIN_DSN is not set")
        pytest.skip("integration tests need CP_TEST_ADMIN_DSN (PostgreSQL superuser DSN)")

    name = f"cp_test_{uuid.uuid4().hex[:10]}"
    admin_url = make_url(admin_dsn)

    async def create() -> None:
        conn = await asyncpg.connect(admin_dsn)
        try:
            exists = await conn.fetchval("select 1 from pg_roles where rolname = $1", APP_ROLE)
            if not exists:
                await conn.execute(
                    f"create role {APP_ROLE} login password '{APP_PASSWORD}' "
                    "nosuperuser nobypassrls"
                )
            await conn.execute(f'create database "{name}"')
        finally:
            await conn.close()

    async def drop() -> None:
        conn = await asyncpg.connect(admin_dsn)
        try:
            await conn.execute(f'drop database if exists "{name}" with (force)')
        finally:
            await conn.close()

    asyncio.run(create())
    owner_url = admin_url.set(drivername="postgresql+asyncpg", database=name)
    app_url = owner_url.set(username=APP_ROLE, password=APP_PASSWORD)
    owner_str = owner_url.render_as_string(hide_password=False)
    app_str = app_url.render_as_string(hide_password=False)

    previous = {k: os.environ.get(k) for k in ("CP_MIGRATION_DATABASE_URL", "CP_APP_DB_ROLE")}
    os.environ["CP_MIGRATION_DATABASE_URL"] = owner_str
    os.environ["CP_APP_DB_ROLE"] = APP_ROLE
    try:
        command.upgrade(Config(str(API_ROOT / "alembic.ini")), "head")
        settings = Settings(
            env="test",
            database_url=app_str,
            migration_database_url=owner_str,
            app_db_role=APP_ROLE,
            cookie_secure=True,
            log_json=True,
            log_level="WARNING",
            # Every test client shares one IP: keep IP limits out of the way except where tested.
            ip_login_limit=100_000,
            ip_register_limit=100_000,
            storage_dir=str(tmp_path_factory.mktemp("storage")),
        )
        yield DbFixture(_asyncpg_dsn(owner_str), _asyncpg_dsn(app_str), settings)
    finally:
        for k, v in previous.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        asyncio.run(drop())


async def _started_container(
    settings: Settings,
    oidc_providers: dict[str, OidcProvider] | None = None,
    job_web: FakeJobWeb | None = None,
    gmail: FakeGmail | None = None,
) -> Container:
    # In-memory queue: tests run the worker explicitly with `run_jobs(client)`.
    container = build_container(
        settings,
        queue_connector=InMemoryConnector(),
        oidc_providers=oidc_providers or {},
        scanner=FakeScanner(),
        # Job sources are read from a fake web: tests never reach the internet.
        public_http=(job_web or FakeJobWeb()).client(),
        # PDFs come from a fake compiler (real Tectonic: tests/integration/test_latex_compile.py).
        compiler=FakeCompiler(),
        # Gmail: off unless a test asks for the fake (no Google client in tests).
        mail_oauth=gmail,
        mail_api=gmail,
    )
    # Periodic tasks fire on the wall clock (minute 17 for the daily discovery): left in, they
    # would start runs in whichever test happens to drain the queue then. Tests call
    # `schedule_due()` themselves.
    container.queue_app.periodic_registry.periodic_tasks.clear()
    await container.start()
    return container


@pytest.fixture
def job_web() -> FakeJobWeb:
    return FakeJobWeb()


@pytest.fixture
async def app_client(test_db: DbFixture, job_web: FakeJobWeb) -> AsyncIterator[AsyncClient]:
    container = await _started_container(test_db.settings, job_web=job_web)
    app = create_app(container=container)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://testserver"
    ) as client:
        client.app = app  # type: ignore[attr-defined]
        client.container = container  # type: ignore[attr-defined]
        yield client
    await container.stop()


# A throwaway 32-byte key, for tests only.
TEST_TOKEN_KEYS = "test1:" + base64.b64encode(bytes(range(32))).decode()


@pytest.fixture
def fake_gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
async def gmail_client(
    test_db: DbFixture, job_web: FakeJobWeb, fake_gmail: FakeGmail
) -> AsyncIterator[AsyncClient]:
    """Like app_client, with Gmail configured against an in-memory Google."""
    settings = test_db.settings.model_copy(update={"token_keys": SecretStr(TEST_TOKEN_KEYS)})
    container = await _started_container(settings, job_web=job_web, gmail=fake_gmail)
    app = create_app(container=container)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="https://testserver"
    ) as client:
        client.app = app  # type: ignore[attr-defined]
        client.container = container  # type: ignore[attr-defined]
        yield client
    await container.stop()


@pytest.fixture
def fake_google() -> FakeOidcProvider:
    return FakeOidcProvider()


@pytest.fixture
async def google_client_factory(
    test_db: DbFixture, fake_google: FakeOidcProvider
) -> AsyncIterator[object]:
    """Like client_factory, with Sign in with Google enabled against a fake provider."""
    container = await _started_container(test_db.settings, {"google": fake_google})
    app = create_app(container=container)
    clients: list[AsyncClient] = []

    def make() -> AsyncClient:
        c = AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver")
        clients.append(c)
        return c

    yield make
    for c in clients:
        await c.aclose()
    await container.stop()


@pytest.fixture
async def client_factory(test_db: DbFixture, job_web: FakeJobWeb) -> AsyncIterator[object]:
    """Build several independent clients (one per simulated user) sharing one app."""
    container = await _started_container(test_db.settings, job_web=job_web)
    app = create_app(container=container)
    clients: list[AsyncClient] = []

    def make() -> AsyncClient:
        c = AsyncClient(transport=ASGITransport(app=app), base_url="https://testserver")
        c.app = app  # type: ignore[attr-defined]
        c.container = container  # type: ignore[attr-defined]
        clients.append(c)
        return c

    yield make
    for c in clients:
        await c.aclose()
    await container.stop()
