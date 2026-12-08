"""Knowledge data is private: other users can't read, change or link to it (API and database)."""

import json
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from careerpilot.knowledge.domain.facts import FactKind, Origin, Provenance
from tests.conftest import DbFixture
from tests.helpers import csrf, register

pytestmark = pytest.mark.integration


async def test_api_isolation(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    await register(bob)
    await alice.put("/api/v1/profile", json={"first_name": "Alice"}, headers=csrf(alice))
    exp = (
        await alice.post(
            "/api/v1/facts/experiences",
            json={"company": "Acme", "title": "CTO"},
            headers=csrf(alice),
        )
    ).json()
    suggestion = await alice.container.knowledge.propose(
        UUID(a["id"]),
        FactKind.SKILL,
        {"name": "Go"},
        origin=Origin(Provenance.DOCUMENT_EXTRACTED),
        reason="cv",
        actor="agent:cv_extractor",
    )
    h = csrf(bob)

    assert (await bob.get("/api/v1/profile")).json()["first_name"] is None
    assert (await bob.get("/api/v1/facts")).json()["experiences"] == []
    assert (await bob.get(f"/api/v1/facts/{exp['id']}/history")).json() == []
    assert (await bob.get("/api/v1/suggestions")).json() == []
    url = f"/api/v1/facts/experiences/{exp['id']}"
    assert (await bob.put(url, json={"company": "x", "title": "y"}, headers=h)).status_code == 404
    assert (await bob.post(f"{url}/validate", headers=h)).status_code == 404
    assert (await bob.delete(url, headers=h)).status_code == 404
    for action in ("accept", "reject"):
        resp = await bob.post(f"/api/v1/suggestions/{suggestion.id}/{action}", json={}, headers=h)
        assert resp.status_code == 404, action

    # Bob cannot hang an achievement off Alice's experience.
    resp = await bob.post(
        "/api/v1/facts/achievements", json={"experience_id": exp["id"], "text": "x"}, headers=h
    )
    assert resp.status_code == 422

    # Alice's data is untouched.
    assert (await alice.get(url.rsplit("/", 1)[0])).json()[0]["data"]["title"] == "CTO"
    assert len((await alice.get("/api/v1/suggestions")).json()) == 1


async def test_database_enforces_isolation_and_append_only_history(
    client_factory: Any, test_db: DbFixture
) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    b = await register(bob)
    exp = (
        await alice.post(
            "/api/v1/facts/experiences",
            json={"company": "Acme", "title": "CTO"},
            headers=csrf(alice),
        )
    ).json()

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for table in ("facts", "profiles", "job_preferences", "fact_suggestions", "fact_revisions"):
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table

        # Even with a raw insert, Bob's row cannot point at Alice's experience: the parent key
        # includes the user id, and foreign key checks would otherwise bypass RLS.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into facts (id, user_id, kind, parent_id, data, provenance, "
                    "created_at, updated_at) values (gen_random_uuid(), $1, 'achievement', $2, "
                    "$3::jsonb, 'user_provided', now(), now())",
                    UUID(b["id"]),
                    UUID(exp["id"]),
                    json.dumps({"experience_id": exp["id"], "text": "x"}),
                )

        # The edit history is append-only for the application role.
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            for statement in (
                "update fact_revisions set actor = 'x'",
                "delete from fact_revisions",
            ):
                with pytest.raises(asyncpg.InsufficientPrivilegeError):
                    async with conn.transaction():
                        await conn.execute(statement)
    finally:
        await conn.close()
