"""AI data at the database level: consent, the LLM bill and runs are per user; the bill is
append-only; a suggestion cannot hang off another user's suggestion."""

from typing import Any
from uuid import UUID

import asyncpg
import pytest

from tests.conftest import DbFixture
from tests.helpers import csrf, register, run_jobs
from tests.integration.test_extraction import consent, cv_document, pending, start, use_fake

pytestmark = pytest.mark.integration


async def test_ai_tables_are_isolated_and_the_bill_is_append_only(
    client_factory: Any, test_db: DbFixture
) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    b = await register(bob)
    use_fake(alice)
    doc = await cv_document(alice)
    await consent(alice)
    await start(alice, doc["id"])
    await run_jobs(alice)
    experience = next(s for s in await pending(alice) if s["kind"] == "experience")

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        tables = ("ai_consents", "llm_calls", "extraction_runs", "fact_suggestions")
        for table in tables:  # no tenant set: nothing visible
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            for table in tables:
                assert await conn.fetchval(f"select count(*) from {table}") == 0, table

        bob_id = UUID(b["id"])
        attempts = {
            # Bob's achievement suggestion under Alice's experience suggestion.
            "insert into fact_suggestions (id, user_id, kind, proposed, reason, provenance, "
            "created_by, status, created_at, parent_suggestion_id) values (gen_random_uuid(), "
            "$1, 'achievement', '{}'::jsonb, 'x', 'document_extracted', 'agent:x', 'pending', "
            "now(), $2)": (bob_id, UUID(experience["id"])),
            # A run on Alice's document.
            "insert into extraction_runs (id, user_id, document_id, version_id, status, "
            "created_at) values (gen_random_uuid(), $1, $2, gen_random_uuid(), 'queued', now())": (
                bob_id,
                UUID(doc["id"]),
            ),
        }
        for statement, args in attempts.items():
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                async with conn.transaction():
                    await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                    await conn.execute(statement, *args)

        for statement in ("update llm_calls set cost_microusd = 0", "delete from llm_calls"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                    await conn.execute(statement)
    finally:
        await conn.close()

    # And through the API, Bob cannot decide Alice's suggestion.
    resp = await bob.post(
        f"/api/v1/suggestions/{experience['id']}/accept", json={}, headers=csrf(bob)
    )
    assert resp.status_code == 404
