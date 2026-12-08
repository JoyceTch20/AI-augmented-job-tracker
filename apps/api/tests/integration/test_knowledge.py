"""Profile, preferences, facts, edit history and suggestions through the API."""

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient

from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.knowledge.domain.facts import FactKind, Origin, Provenance
from careerpilot.shared.errors import PermissionDeniedError
from tests.helpers import csrf, register

pytestmark = pytest.mark.integration

CV_ORIGIN = Origin(
    Provenance.DOCUMENT_EXTRACTED, source_span={"quote": "Python, SQL"}, confidence=0.8
)


def knowledge(client: AsyncClient) -> KnowledgeService:
    return client.container.knowledge  # type: ignore[attr-defined, no-any-return]


async def create(client: AsyncClient, slug: str, body: dict[str, Any]) -> dict[str, Any]:
    resp = await client.post(f"/api/v1/facts/{slug}", json=body, headers=csrf(client))
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def test_profile_and_preferences_round_trip_with_history(app_client: AsyncClient) -> None:
    await register(app_client)
    h = csrf(app_client)
    assert (await app_client.get("/api/v1/profile")).json()["first_name"] is None

    profile = {"first_name": "Grace", "last_name": "Hopper", "country": "FR", "city": "Paris"}
    resp = await app_client.put("/api/v1/profile", json=profile, headers=h)
    assert resp.status_code == 200 and resp.json()["city"] == "Paris"
    await app_client.put("/api/v1/profile", json={**profile, "city": "Lyon"}, headers=h)
    await app_client.put("/api/v1/profile", json={**profile, "city": "Lyon"}, headers=h)  # no-op
    history = (await app_client.get("/api/v1/profile/history")).json()
    assert [r["op"] for r in history] == ["update", "create"]
    assert history[0]["before"]["city"] == "Paris" and history[0]["after"]["city"] == "Lyon"

    bad = await app_client.put("/api/v1/profile", json={"country": "France"}, headers=h)
    assert bad.status_code == 422

    prefs = {
        "target_titles": ["Backend engineer"],
        "contract_types": ["cdi"],
        "remote_policy": "hybrid",
    }
    resp = await app_client.put("/api/v1/preferences", json=prefs, headers=h)
    assert resp.status_code == 200 and resp.json()["salary_currency"] == "EUR"
    assert (await app_client.get("/api/v1/preferences")).json()["remote_policy"] == "hybrid"


async def test_fact_lifecycle_with_history(app_client: AsyncClient) -> None:
    await register(app_client)
    h = csrf(app_client)
    exp = await create(
        app_client, "experiences", {"company": "Acme", "title": "Engineer", "start_ym": "2021-01"}
    )
    assert exp["kind"] == "experience" and exp["origin"]["provenance"] == "user_provided"

    ach = await create(
        app_client, "achievements", {"experience_id": exp["id"], "text": "Cut latency by 40%"}
    )
    resp = await app_client.put(
        f"/api/v1/facts/experiences/{exp['id']}",
        json={"company": "Acme", "title": "Senior engineer", "start_ym": "2021-01"},
        headers=h,
    )
    assert resp.status_code == 200 and resp.json()["data"]["title"] == "Senior engineer"
    assert resp.json()["origin"]["provenance"] == "user_provided"

    everything = (await app_client.get("/api/v1/facts")).json()
    assert [e["id"] for e in everything["experiences"]] == [exp["id"]]
    assert [a["id"] for a in everything["achievements"]] == [ach["id"]]
    assert everything["skills"] == []

    # Wrong kind in the path: not found, not a silent cross-kind edit.
    wrong = await app_client.put(f"/api/v1/facts/skills/{exp['id']}", json={"name": "x"}, headers=h)
    assert wrong.status_code == 404

    # Deleting the experience deletes its achievements; both deletions are in the history.
    resp = await app_client.delete(f"/api/v1/facts/experiences/{exp['id']}", headers=h)
    assert resp.status_code == 204
    assert (await app_client.get("/api/v1/facts/achievements")).json() == []
    exp_history = (await app_client.get(f"/api/v1/facts/{exp['id']}/history")).json()
    assert [r["op"] for r in exp_history] == ["delete", "update", "create"]
    ach_history = (await app_client.get(f"/api/v1/facts/{ach['id']}/history")).json()
    assert [r["op"] for r in ach_history] == ["delete", "create"]
    assert ach_history[0]["reason"] == "parent deleted"


async def test_validation_and_duplicates(app_client: AsyncClient) -> None:
    await register(app_client)
    h = csrf(app_client)
    resp = await app_client.post(
        "/api/v1/facts/experiences",
        json={"company": "Acme", "title": "x", "start_ym": "2022-05", "end_ym": "2021-01"},
        headers=h,
    )
    assert resp.status_code == 422

    await create(app_client, "skills", {"name": "Python", "proficiency": 4})
    dup = await app_client.post("/api/v1/facts/skills", json={"name": "python"}, headers=h)
    assert dup.status_code == 409 and dup.json()["code"] == "FACT_DUPLICATE"
    await create(app_client, "languages", {"language": "fr", "level": "native"})
    dup = await app_client.post("/api/v1/facts/languages", json={"language": "fr"}, headers=h)
    assert dup.status_code == 409

    # An achievement must hang off one of the user's own experiences.
    resp = await app_client.post(
        "/api/v1/facts/achievements",
        json={"experience_id": "00000000-0000-7000-8000-000000000000", "text": "x"},
        headers=h,
    )
    assert resp.status_code == 422 and resp.json()["code"] == "FACT_INVALID"

    # Field problems come back one by one, like request validation errors.
    resp = await app_client.post(
        "/api/v1/facts/experiences",
        json={"company": "Acme", "title": "Dev", "start_ym": "2024-05", "end_ym": "2023-01"},
        headers=h,
    )
    body = resp.json()
    assert resp.status_code == 422 and body["code"] == "REQUEST_INVALID"
    assert [(e["loc"], e["type"]) for e in body["errors"]] == [(["body"], "value_error")]
    resp = await app_client.post(
        "/api/v1/facts/skills", json={"name": "Go", "last_used_ym": "May 2024"}, headers=h
    )
    assert [(e["loc"], e["type"]) for e in resp.json()["errors"]] == [
        (["body", "last_used_ym"], "string_pattern_mismatch")
    ]


async def test_suggestions_accept_edit_and_reject(app_client: AsyncClient) -> None:
    me = await register(app_client)
    user_id = UUID(me["id"])
    h = csrf(app_client)
    svc = knowledge(app_client)
    accepted = await svc.propose(
        user_id,
        FactKind.SKILL,
        {"name": "Python"},
        origin=CV_ORIGIN,
        reason="Listed under skills",
        actor="agent:cv_extractor",
    )
    edited = await svc.propose(
        user_id,
        FactKind.SKILL,
        {"name": "Postgre"},
        origin=CV_ORIGIN,
        reason="Listed under skills",
        actor="agent:cv_extractor",
    )
    rejected = await svc.propose(
        user_id,
        FactKind.SKILL,
        {"name": "Cobol"},
        origin=CV_ORIGIN,
        reason="Listed under skills",
        actor="agent:cv_extractor",
    )
    pending = (await app_client.get("/api/v1/suggestions")).json()
    assert {s["proposed"]["name"] for s in pending} == {"Python", "Postgre", "Cobol"}
    assert (await app_client.get("/api/v1/facts/skills")).json() == []  # nothing until accepted

    resp = await app_client.post(f"/api/v1/suggestions/{accepted.id}/accept", json={}, headers=h)
    assert resp.status_code == 200, resp.text
    fact = resp.json()
    assert fact["kind"] == "skill" and fact["origin"]["provenance"] == "user_validated"
    assert fact["origin"]["source_span"] == {"quote": "Python, SQL"}
    assert fact["origin"]["confidence"] == 0.8

    resp = await app_client.post(
        f"/api/v1/suggestions/{edited.id}/accept",
        json={"data": {"name": "PostgreSQL", "proficiency": 3}},
        headers=h,
    )
    assert resp.status_code == 200 and resp.json()["data"]["name"] == "PostgreSQL"

    resp = await app_client.post(f"/api/v1/suggestions/{rejected.id}/reject", headers=h)
    assert resp.status_code == 200 and resp.json()["status"] == "rejected"

    again = await app_client.post(f"/api/v1/suggestions/{accepted.id}/accept", json={}, headers=h)
    assert again.status_code == 409 and again.json()["code"] == "SUGGESTION_DECIDED"
    names = sorted(s["data"]["name"] for s in (await app_client.get("/api/v1/facts/skills")).json())
    assert names == ["PostgreSQL", "Python"]
    assert (await app_client.get("/api/v1/suggestions")).json() == []
    history = (await app_client.get(f"/api/v1/facts/{fact['id']}/history")).json()
    assert history[0]["op"] == "create" and history[0]["actor"] == "user"
    assert history[0]["reason"] == f"suggestion {accepted.id} accepted"


async def test_agents_never_overwrite_the_users_facts(app_client: AsyncClient) -> None:
    me = await register(app_client)
    user_id = UUID(me["id"])
    svc = knowledge(app_client)
    mine = await create(app_client, "skills", {"name": "Rust", "proficiency": 2})

    with pytest.raises(PermissionDeniedError) as err:
        await svc.agent_update(
            user_id,
            UUID(mine["id"]),
            {"name": "Rust", "proficiency": 5},
            origin=CV_ORIGIN,
            actor="agent:cv_extractor",
        )
    assert err.value.code == "FACT_PROTECTED"

    # The agent's route is a suggestion on that fact, which the user can accept.
    suggestion = await svc.propose(
        user_id,
        FactKind.SKILL,
        {"name": "Rust", "proficiency": 5},
        origin=CV_ORIGIN,
        reason="CV says expert",
        actor="agent:cv_extractor",
        target_id=UUID(mine["id"]),
    )
    resp = await app_client.post(
        f"/api/v1/suggestions/{suggestion.id}/accept", json={}, headers=csrf(app_client)
    )
    assert resp.status_code == 200 and resp.json()["id"] == mine["id"]
    assert resp.json()["data"]["proficiency"] == 5

    current = (await app_client.get("/api/v1/facts/skills")).json()[0]
    assert current["data"]["proficiency"] == 5
    assert current["origin"]["provenance"] == "user_validated"


async def test_user_validates_a_machine_fact(app_client: AsyncClient) -> None:
    """Machine-made facts (written by agents in later phases) are confirmed by the user."""
    me = await register(app_client)
    user_id = UUID(me["id"])
    svc = knowledge(app_client)
    # Seed a machine-made fact the way an agent would (no user-facing route creates one).
    from careerpilot.knowledge.domain.facts import Fact, parse_fields
    from careerpilot.shared.clock import utcnow
    from careerpilot.shared.ids import uuid7

    now = utcnow()
    seeded = Fact(
        uuid7(),
        user_id,
        FactKind.LANGUAGE,
        parse_fields(FactKind.LANGUAGE, {"language": "en"}),
        CV_ORIGIN,
        now,
        now,
    )
    async with svc.tx(user_id) as tx:
        await svc.repos.facts(tx).add(seeded)

    refreshed = await svc.agent_update(
        user_id,
        seeded.id,
        {"language": "en", "level": "C1"},
        origin=CV_ORIGIN,
        actor="agent:cv_extractor",
    )
    assert refreshed.origin.provenance is Provenance.DOCUMENT_EXTRACTED

    resp = await app_client.post(
        f"/api/v1/facts/languages/{seeded.id}/validate", headers=csrf(app_client)
    )
    assert resp.status_code == 200
    assert resp.json()["origin"]["provenance"] == "user_validated"
    assert resp.json()["origin"]["validated_at"] is not None
    ops = [r["op"] for r in (await app_client.get(f"/api/v1/facts/{seeded.id}/history")).json()]
    assert ops == ["validate", "update"]
