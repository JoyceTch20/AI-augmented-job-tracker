"""Match data at the database level: results and settings are per user, and a result cannot
point at another user's posting."""

from typing import Any
from uuid import UUID

import asyncpg
import pytest

from tests.conftest import DbFixture
from tests.helpers import register
from tests.integration.test_matching import DATA_JOB, match, paste, profile

pytestmark = pytest.mark.integration


async def test_match_tables_are_isolated(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    b = await register(bob)
    await profile(alice)
    job = await paste(alice, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    await match(alice, job)
    await alice.put(
        "/api/v1/matching/config",
        json={"preset": "skills_first"},
        headers={"X-CSRF-Token": alice.cookies.get("cp_csrf", "")},
    )

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for table in ("match_results", "match_settings"):
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            for table in ("match_results", "match_settings"):
                assert await conn.fetchval(f"select count(*) from {table}") == 0, table
            assert await conn.execute("update match_results set score = 100") == "UPDATE 0"
        # Bob's result on Alice's posting.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into match_results (id, user_id, posting_id, score, confidence, "
                    "preset, result, profile_hash, posting_hash, created_at, updated_at) values "
                    "(gen_random_uuid(), $1, $2, 99, 1, 'balanced', '{}'::jsonb, $3, $3, now(), "
                    "now())",
                    UUID(b["id"]),
                    UUID(job),
                    "0" * 64,
                )
        # A score outside 0-100 is refused by the database too.
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into match_settings (user_id, preset, updated_at) values "
                    "($1, 'balanced', now())",
                    UUID(b["id"]),
                )
                await conn.execute("update job_postings set match_score = 101")
                await conn.execute(
                    "insert into job_postings (id, user_id, title, company, company_norm, "
                    "description, fingerprint, simhash, remote, status, decision, starred, "
                    "discovered_via, first_seen_at, last_seen_at, match_score) values "
                    "(gen_random_uuid(), $1, 't', 'c', 'c', 'd', $2, 0, 'unknown', 'open', "
                    "'new', false, 'paste', now(), now(), 101)",
                    UUID(b["id"]),
                    "1" * 64,
                )
    finally:
        await conn.close()
