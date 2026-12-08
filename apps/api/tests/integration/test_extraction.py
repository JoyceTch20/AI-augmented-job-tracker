"""AI extraction through the API: consent, budget, grounded suggestions, review, isolation.

The model is a fake (tests/fakes.py); the real Claude adapter is unit-tested against a mocked
HTTP transport in tests/unit/test_extraction.py.
"""

from typing import Any
from uuid import UUID

import asyncpg
import pytest
from httpx import AsyncClient

from careerpilot.extraction.application.ports import ExtractorError
from careerpilot.extraction.application.services import ExtractionService
from careerpilot.extraction.domain.model import (
    CONSENT_NOTICE_VERSION,
    Candidate,
    FailureReason,
    LlmUsage,
)
from careerpilot.knowledge.domain.facts import FactKind
from tests import samples
from tests.conftest import DbFixture
from tests.fakes import FakeFactExtractor
from tests.helpers import csrf, register, run_jobs

pytestmark = pytest.mark.integration

CV = (
    "Grace Hopper",
    "Acme Corp - Senior software engineer, 2019-2023",
    "Cut build time by 40 percent",
    "Skills: Python, PostgreSQL",
)

EN_DASH_QUOTE = "Acme Corp \N{EN DASH} Senior software engineer"


def service(client: AsyncClient) -> ExtractionService:
    return client.container.extraction  # type: ignore[attr-defined, no-any-return]


def candidates() -> list[Candidate]:
    achievement = Candidate(
        FactKind.ACHIEVEMENT, {"text": "Cut build time by 40%"}, "cut build time by 40 percent", 0.9
    )
    return [
        Candidate(
            FactKind.EXPERIENCE,
            {
                "company": "Acme Corp",
                "title": "Senior software engineer",
                "start_ym": "2019-01",
                "end_ym": "2023-12",
            },
            EN_DASH_QUOTE,  # still grounded after normalising the dash
            0.95,
            [achievement],
        ),
        Candidate(FactKind.SKILL, {"name": "Python"}, "Python, PostgreSQL", 0.9),
        Candidate(FactKind.SKILL, {"name": "Kubernetes"}, "Kubernetes", 0.8),  # not in the CV
        Candidate(FactKind.LANGUAGE, {"language": "English"}, "Grace Hopper", 0.5),  # invalid
    ]


def use_fake(client: AsyncClient, items: list[Candidate] | None = None) -> FakeFactExtractor:
    fake = FakeFactExtractor(candidates() if items is None else items)
    service(client).extractor = fake
    return fake


async def cv_document(client: AsyncClient, kind: str = "cv") -> dict[str, Any]:
    resp = await client.post(
        "/api/v1/documents",
        files={"file": ("cv.pdf", samples.pdf(CV), "application/octet-stream")},
        data={"kind": kind},
        headers=csrf(client),
    )
    assert resp.status_code == 201, resp.text
    await run_jobs(client)  # scan + text extraction
    doc: dict[str, Any] = resp.json()
    return doc


async def consent(client: AsyncClient) -> None:
    resp = await client.put(
        "/api/v1/ai/consent", json={"notice_version": CONSENT_NOTICE_VERSION}, headers=csrf(client)
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["consent"] is True


async def start(client: AsyncClient, document_id: str, expect: int = 202) -> dict[str, Any]:
    resp = await client.post(f"/api/v1/documents/{document_id}/extract", headers=csrf(client))
    assert resp.status_code == expect, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def runs(client: AsyncClient, document_id: str | None = None) -> list[dict[str, Any]]:
    params = {"document_id": document_id} if document_id else {}
    resp = await client.get("/api/v1/extraction-runs", params=params)
    assert resp.status_code == 200, resp.text
    body: list[dict[str, Any]] = resp.json()
    return body


async def pending(client: AsyncClient) -> list[dict[str, Any]]:
    body: list[dict[str, Any]] = (await client.get("/api/v1/suggestions")).json()
    return body


async def test_not_configured_without_a_key(app_client: AsyncClient) -> None:
    await register(app_client)
    service(app_client).extractor = None
    status = (await app_client.get("/api/v1/ai/status")).json()
    assert status["configured"] is False and status["consent"] is False
    doc = await cv_document(app_client)
    await consent(app_client)
    assert (await start(app_client, doc["id"], 409))["code"] == "AI_NOT_CONFIGURED"


async def test_consent_is_required_and_can_be_withdrawn(app_client: AsyncClient) -> None:
    await register(app_client)
    fake = use_fake(app_client)
    doc = await cv_document(app_client)
    assert (await start(app_client, doc["id"], 409))["code"] == "CONSENT_REQUIRED"

    old = await app_client.put(
        "/api/v1/ai/consent", json={"notice_version": "2000-01-01"}, headers=csrf(app_client)
    )
    assert old.status_code == 422 and old.json()["code"] == "CONSENT_NOTICE_OUTDATED"

    await consent(app_client)
    run = await start(app_client, doc["id"])
    # Withdrawn before the worker picks it up: nothing is sent to the provider.
    resp = await app_client.delete("/api/v1/ai/consent", headers=csrf(app_client))
    assert resp.json()["consent"] is False
    await run_jobs(app_client)
    [done] = await runs(app_client, doc["id"])
    assert done["id"] == run["id"]
    assert (done["status"], done["error"]) == ("failed", "no_consent")
    assert fake.texts == []


async def test_extraction_proposes_grounded_suggestions(
    app_client: AsyncClient, test_db: DbFixture
) -> None:
    await register(app_client)
    fake = use_fake(app_client)
    doc = await cv_document(app_client)
    await consent(app_client)

    run = await start(app_client, doc["id"])
    assert run["status"] == "queued"
    again = await start(app_client, doc["id"])  # in flight: the same run, not a second one
    assert again["id"] == run["id"]

    await run_jobs(app_client)
    [done] = await runs(app_client, doc["id"])
    assert done["status"] == "done", done
    # Kubernetes (quote not in the CV) and "English" (not an ISO code) are dropped.
    assert (done["proposed_count"], done["dropped_count"]) == (3, 2)
    assert "Acme Corp - Senior software engineer" in fake.texts[0]

    suggestions = {s["kind"]: s for s in await pending(app_client)}
    assert set(suggestions) == {"experience", "achievement", "skill"}
    experience, achievement = suggestions["experience"], suggestions["achievement"]
    assert experience["provenance"] == "document_extracted"
    assert experience["created_by"] == "agent:cv_extractor"
    assert experience["source_document_id"] == doc["id"]
    assert experience["source_span"]["quote"] == EN_DASH_QUOTE
    assert achievement["parent_suggestion_id"] == experience["id"]
    assert "experience_id" not in achievement["proposed"]

    # The achievement waits for its experience.
    early = await app_client.post(
        f"/api/v1/suggestions/{achievement['id']}/accept", json={}, headers=csrf(app_client)
    )
    assert early.status_code == 409 and early.json()["code"] == "SUGGESTION_PARENT_PENDING"
    exp_fact = (
        await app_client.post(
            f"/api/v1/suggestions/{experience['id']}/accept", json={}, headers=csrf(app_client)
        )
    ).json()
    ach_fact = (
        await app_client.post(
            f"/api/v1/suggestions/{achievement['id']}/accept",
            json={"data": {"text": "Cut CI build time by 40%"}},  # edited before accepting
            headers=csrf(app_client),
        )
    ).json()
    assert exp_fact["origin"]["provenance"] == "user_validated"
    assert ach_fact["data"] == {"experience_id": exp_fact["id"], "text": "Cut CI build time by 40%"}
    assert ach_fact["origin"]["provenance"] == "user_validated"
    assert ach_fact["origin"]["source_span"]["quote"] == "cut build time by 40 percent"

    # The call is on the user's bill; the prompt and the output are not stored.
    status = (await app_client.get("/api/v1/ai/status")).json()
    assert status["spent_usd"] == pytest.approx(0.032)  # 3k in at $4/M + 1k out at $20/M
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        call = await conn.fetchrow(
            "select c.* from llm_calls c join extraction_runs r on r.llm_call_id = c.id "
            "where r.id = $1",
            UUID(run["id"]),
        )
        assert call is not None
        assert (call["purpose"], call["outcome"], call["cost_microusd"]) == (
            "cv_extraction",
            "ok",
            32_000,
        )
        actions = [
            r["action"]
            for r in await conn.fetch(
                "select action from audit_log where target_id = $1 order by id", doc["id"]
            )
        ]
        assert "extraction.requested" in actions and "extraction.finished" in actions
    finally:
        await conn.close()


async def test_running_again_does_not_repeat_known_facts(app_client: AsyncClient) -> None:
    await register(app_client)
    use_fake(app_client)
    doc = await cv_document(app_client)
    await consent(app_client)
    await start(app_client, doc["id"])
    await run_jobs(app_client)
    by_kind = {s["kind"]: s for s in await pending(app_client)}
    await app_client.post(
        f"/api/v1/suggestions/{by_kind['experience']['id']}/accept",
        json={},
        headers=csrf(app_client),
    )

    await start(app_client, doc["id"])
    await run_jobs(app_client)
    latest = (await runs(app_client, doc["id"]))[0]
    assert latest["status"] == "done" and latest["proposed_count"] == 0
    # Still one experience fact, one pending achievement (under it) and one pending skill.
    facts = (await app_client.get("/api/v1/facts")).json()
    assert len(facts["experiences"]) == 1
    assert sorted(s["kind"] for s in await pending(app_client)) == ["achievement", "skill"]


async def test_only_cvs_and_within_budget(app_client: AsyncClient) -> None:
    await register(app_client)
    use_fake(app_client)
    await consent(app_client)
    other = await cv_document(app_client, kind="evidence")
    assert (await start(app_client, other["id"], 422))["code"] == "EXTRACTION_NOT_CV"

    doc = await cv_document(app_client)
    service(app_client).monthly_budget_microusd = 10_000  # $0.01: less than one call's cap
    try:
        assert (await start(app_client, doc["id"], 409))["code"] == "AI_BUDGET_EXCEEDED"
    finally:
        service(app_client).monthly_budget_microusd = 5_000_000


async def test_refusal_is_recorded_and_billed(app_client: AsyncClient) -> None:
    await register(app_client)
    fake = use_fake(app_client)
    fake.error = ExtractorError(
        FailureReason.REFUSED, LlmUsage("claude-opus-5-5", input_tokens=1_000)
    )
    doc = await cv_document(app_client)
    await consent(app_client)
    await start(app_client, doc["id"])
    await run_jobs(app_client)
    [run] = await runs(app_client, doc["id"])
    assert (run["status"], run["error"], run["proposed_count"]) == ("failed", "refused", 0)
    assert await pending(app_client) == []
    status = (await app_client.get("/api/v1/ai/status")).json()
    assert status["spent_usd"] == pytest.approx(0.004)


async def test_runs_are_private(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    use_fake(alice)
    doc = await cv_document(alice)
    await consent(alice)
    await start(alice, doc["id"])
    await consent(bob)
    assert (await start(bob, doc["id"], 404))["code"] == "DOCUMENT_NOT_FOUND"
    assert await runs(bob) == []
    assert len(await runs(alice)) == 1
