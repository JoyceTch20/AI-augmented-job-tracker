"""Jobs data at the database level: boards, postings, sightings and runs are per user; a
sighting cannot point at another user's posting; the scheduler's function leaks user ids only;
the app role cannot delete postings."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from tests import job_samples as js
from tests.conftest import DbFixture
from tests.fakes import FakeJobWeb
from tests.helpers import register
from tests.integration.test_jobs import discover, feed, follow, publish_boards

pytestmark = pytest.mark.integration

TABLES = ("job_boards", "job_postings", "job_sightings", "discovery_runs")


async def test_jobs_tables_are_isolated(
    client_factory: Any, job_web: FakeJobWeb, test_db: DbFixture
) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    b = await register(bob)
    publish_boards(job_web, js.gh_job(1, "Backend Engineer"))
    await follow(alice, "greenhouse", "acme")
    await discover(alice)
    [job] = await feed(alice)

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for table in TABLES:  # no tenant set: nothing visible
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            for table in TABLES:
                assert await conn.fetchval(f"select count(*) from {table}") == 0, table
            # Updates through RLS touch nothing of Alice's.
            status = await conn.execute("update job_postings set decision = 'dismissed'")
            assert status == "UPDATE 0"
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", a["id"])
            assert await conn.fetchval("select count(*) from job_postings") == 1

        # Bob's sighting under Alice's posting.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into job_sightings (id, user_id, posting_id, source, external_id, "
                    "collected_at, last_seen_at) values (gen_random_uuid(), $1, $2, 'paste', "
                    "'x', now(), now())",
                    UUID(b["id"]),
                    UUID(job["id"]),
                )
        # Writing a row for another user is refused by the policy.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into discovery_runs (id, user_id, trigger, status, created_at) "
                    "values (gen_random_uuid(), $1, 'manual', 'running', now())",
                    UUID(a["id"]),
                )
        # Postings are never deleted by the app (closed instead).
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", a["id"])
                await conn.execute("delete from job_postings")

        # The scheduler's function returns user ids, nothing else.
        future = datetime.now(UTC) + timedelta(days=1)
        rows = await conn.fetch("select * from due_discovery_users($1, 1000)", future)
        assert [list(r.keys()) for r in rows][:1] == [["due_discovery_users"]]
        assert UUID(a["id"]) in {r[0] for r in rows}
        assert UUID(b["id"]) not in {r[0] for r in rows}  # Bob follows no board
    finally:
        await conn.close()
