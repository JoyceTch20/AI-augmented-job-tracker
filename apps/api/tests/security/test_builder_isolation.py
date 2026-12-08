"""Application drafts at the database level: both tables are per user, a draft cannot point at
another user's posting, a version cannot hang off another user's draft, the app role cannot
delete, and an approved draft must name the versions that were approved."""

from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from tests.conftest import DbFixture
from tests.helpers import register, run_jobs
from tests.integration.test_builder import background, start
from tests.integration.test_matching import DATA_JOB, paste

pytestmark = pytest.mark.integration

TABLES = ("application_drafts", "draft_versions")

INSERT_DRAFT = (
    "insert into application_drafts (id, user_id, posting_id, language, template, max_pages, "
    "status, created_at, updated_at) values ($1, $2, $3, 'en', 'classic', 1, $4, now(), now())"
)
INSERT_VERSION = (
    "insert into draft_versions (id, user_id, draft_id, kind, number, edited, content, "
    "content_sha256, validation, render_status, created_at) values (gen_random_uuid(), $1, $2, "
    "'cv', 99, false, '{}'::jsonb, $3, '{}'::jsonb, 'pending', now())"
)


async def as_user(conn: asyncpg.Connection, user_id: str) -> None:
    await conn.execute("select set_config('app.user_id', $1, true)", user_id)


async def test_draft_tables_are_isolated(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    b = await register(bob)
    await background(alice)
    job = await paste(alice, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    draft = await start(alice, job)
    await run_jobs(alice)
    bob_job = await paste(bob, "Data Engineer", "Other Co", DATA_JOB, "Paris, France")

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        # No tenant set: nothing visible.
        for table in TABLES:
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        # Alice sees her draft and its two versions.
        async with conn.transaction():
            await as_user(conn, a["id"])
            assert await conn.fetchval("select count(*) from application_drafts") == 1
            assert await conn.fetchval("select count(*) from draft_versions") == 2
        # Bob sees and changes nothing of hers.
        async with conn.transaction():
            await as_user(conn, b["id"])
            for table in TABLES:
                assert await conn.fetchval(f"select count(*) from {table}") == 0, table
            assert await conn.execute("update application_drafts set status = 'discarded'") == (
                "UPDATE 0"
            )
            assert await conn.execute("update draft_versions set edited = true") == "UPDATE 0"
        # Bob's draft on Alice's posting.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_DRAFT, uuid4(), UUID(b["id"]), UUID(job), "review")
        # Bob's version on Alice's draft.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_VERSION, UUID(b["id"]), UUID(draft["id"]), "0" * 64)
        # Writing a row for someone else is refused by the policy.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_DRAFT, uuid4(), UUID(a["id"]), UUID(job), "review")
        # An approved draft must name both approved versions.
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_DRAFT, uuid4(), UUID(b["id"]), UUID(bob_job), "approved")
        # Only one live draft per job.
        with pytest.raises(asyncpg.UniqueViolationError):
            async with conn.transaction():
                await as_user(conn, a["id"])
                await conn.execute(INSERT_DRAFT, uuid4(), UUID(a["id"]), UUID(job), "review")
        # The app role cannot delete history.
        for table in TABLES:
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await as_user(conn, a["id"])
                    await conn.execute(f"delete from {table}")
    finally:
        await conn.close()
