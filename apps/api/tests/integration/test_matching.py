"""Matching through the API: scores after imports, the breakdown, staleness, presets, sorting."""

from typing import Any

import pytest
from httpx import AsyncClient

from tests.helpers import csrf, register, run_jobs
from tests.integration.test_knowledge import create

pytestmark = pytest.mark.integration

DATA_JOB = """Requirements:
- 3+ years of experience as a data engineer
- Python, SQL and Airflow
- Fluent English
Nice to have: Kafka
CDI in Paris."""

JAVA_JOB = """Requirements:
- Java and Spring Boot
- 5+ years of experience
- Fluent German required
Berlin office."""


async def profile(client: AsyncClient) -> dict[str, Any]:
    """A data engineer: two skills, one job using Airflow, English, Paris, permanent."""
    h = csrf(client)
    python = await create(client, "skills", {"name": "Python"})
    await create(client, "skills", {"name": "postgres"})
    job = await create(
        client,
        "experiences",
        {
            "company": "Acme",
            "title": "Data Engineer",
            "start_ym": "2020-01",
            "end_ym": "2024-12",
            "description": "Airflow pipelines and SQL models.",
        },
    )
    await create(client, "languages", {"language": "en", "level": "C1"})
    assert (
        await client.put(
            "/api/v1/preferences",
            json={"contract_types": ["cdi"], "locations": [{"label": "Paris"}]},
            headers=h,
        )
    ).status_code == 200
    return {"python": python["id"], "job": job["id"]}


async def paste(client: AsyncClient, title: str, company: str, text: str, where: str) -> str:
    resp = await client.post(
        "/api/v1/jobs/import-text",
        json={"title": title, "company": company, "text": text, "location": where},
        headers=csrf(client),
    )
    assert resp.status_code == 201, resp.text
    job_id: str = resp.json()["job"]["id"]
    return job_id


async def match(client: AsyncClient, job_id: str) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/jobs/{job_id}/match")
    assert resp.status_code == 200, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def test_imports_are_scored_and_explained(app_client: AsyncClient) -> None:
    await register(app_client)
    ids = await profile(app_client)
    data = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    java = await paste(app_client, "Backend Engineer", "Berliner", JAVA_JOB, "Berlin, Germany")
    await run_jobs(app_client)  # the import hook queued a refresh

    feed = (await app_client.get("/api/v1/jobs", params={"sort": "score"})).json()
    assert [j["id"] for j in feed] == [data, java]  # best compatibility first
    assert feed[0]["match_score"] > 70 > feed[1]["match_score"]
    assert 0 < feed[0]["match_confidence"] <= 1

    result = await match(app_client, data)
    assert result["score"] == feed[0]["match_score"]
    skills = {s["requirement"]: s for s in result["skills"]}
    assert skills["Python"]["status"] == "matched"
    assert ids["python"] in skills["Python"]["evidence_fact_ids"]  # traced to the user's fact
    assert skills["SQL"]["status"] == "matched"  # "postgres" implies SQL
    assert ids["job"] in skills["Airflow"]["evidence_fact_ids"]  # shown in the experience
    assert skills["Kafka"] == {**skills["Kafka"], "status": "missing", "importance": "preferred"}
    assert result["requirements"]["min_years"] == 3
    assert "compatibility" in result["explanation"].lower()
    dims = {d["dimension"]: d for d in result["dimensions"]}
    assert dims["location"]["value"] == 1.0 and dims["contract"]["value"] == 1.0

    java_result = await match(app_client, java)
    assert {f["code"] for f in java_result["eligibility"]} >= {"language"}
    assert java_result["score"] is not None  # low, but never hidden (FR-03.5)
    assert len(feed) == 2


async def test_scores_follow_profile_changes_and_presets(app_client: AsyncClient) -> None:
    await register(app_client)
    await profile(app_client)
    job = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    await run_jobs(app_client)
    before = await match(app_client, job)
    status = (await app_client.post("/api/v1/matching/refresh", headers=csrf(app_client))).json()
    assert status == {"stale": 0, "total": 1, "queued": False}

    # A new skill makes every result stale; reading one recomputes it at once.
    await create(app_client, "skills", {"name": "Kafka"})
    status = (await app_client.post("/api/v1/matching/refresh", headers=csrf(app_client))).json()
    assert status["stale"] == 1 and status["queued"] is True
    after = await match(app_client, job)
    assert after["score"] > before["score"]
    assert after["computed_at"] > before["computed_at"]
    await run_jobs(app_client)
    feed = (await app_client.get("/api/v1/jobs")).json()
    assert feed[0]["match_score"] == after["score"]

    config = (await app_client.get("/api/v1/matching/config")).json()
    assert config["preset"] == "balanced"
    assert {p["name"] for p in config["presets"]} == {
        "balanced",
        "skills_first",
        "preferences_first",
    }
    resp = await app_client.put(
        "/api/v1/matching/config", json={"preset": "skills_first"}, headers=csrf(app_client)
    )
    assert resp.status_code == 200 and resp.json()["preset"] == "skills_first"
    assert (await match(app_client, job))["preset"] == "skills_first"
    bad = await app_client.put(
        "/api/v1/matching/config", json={"preset": "luck"}, headers=csrf(app_client)
    )
    assert bad.status_code == 422


async def test_an_empty_profile_gets_no_score(app_client: AsyncClient) -> None:
    await register(app_client)
    job = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    result = await match(app_client, job)
    assert result["score"] is None
    assert "not enough information" in result["explanation"].lower()


async def test_matches_are_private(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    await profile(alice)
    job = await paste(alice, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    await match(alice, job)
    assert (await bob.get(f"/api/v1/jobs/{job}/match")).status_code == 404
    assert (await bob.get("/api/v1/matching/config")).json()["preset"] == "balanced"
