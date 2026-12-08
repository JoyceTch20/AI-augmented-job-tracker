"""Application drafts through the API: the prepare_application workflow, edits, the truth gate,
PDFs, approval with hash echo, privacy."""

from typing import Any

import pytest
from httpx import AsyncClient

from tests.helpers import csrf, register, run_jobs
from tests.integration.test_knowledge import create
from tests.integration.test_matching import DATA_JOB, paste

pytestmark = pytest.mark.integration

PLATFORM_JOB = """We run a cloud platform for banks.
Requirements:
- Kubernetes and Python required
- 3+ years in operations
CDI in Paris, hybrid."""


async def background(client: AsyncClient) -> dict[str, Any]:
    """A confirmed background: name, one job with an achievement, skills, a degree."""
    h = csrf(client)
    resp = await client.put(
        "/api/v1/profile",
        json={"first_name": "Dana", "last_name": "Martin", "city": "Paris", "country": "FR"},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    job = await create(
        client,
        "experiences",
        {"company": "Acme", "title": "Data Engineer", "start_ym": "2020-01", "end_ym": "2024-12"},
    )
    ach = await create(
        client,
        "achievements",
        {"experience_id": job["id"], "text": "Cut pipeline costs by 30% by rewriting Airflow DAGs"},
    )
    for name in ("Python", "SQL", "Airflow"):
        await create(client, "skills", {"name": name})
    await create(
        client, "education", {"institution": "Université Paris-Saclay", "degree": "Master"}
    )
    return {"job": job["id"], "achievement": ach["id"]}


async def start(client: AsyncClient, job_id: str, **body: Any) -> dict[str, Any]:
    resp = await client.post(
        f"/api/v1/jobs/{job_id}/application-draft", json=body, headers=csrf(client)
    )
    assert resp.status_code == 202, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def detail(client: AsyncClient, draft_id: str) -> dict[str, Any]:
    resp = await client.get(f"/api/v1/application-drafts/{draft_id}")
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def ready_draft(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any], str]:
    await register(client)
    ids = await background(client)
    job_id = await paste(client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    draft = await start(client, job_id)
    await run_jobs(client)
    return await detail(client, draft["id"]), ids, job_id


async def test_build_review_edit_approve(app_client: AsyncClient) -> None:
    await register(app_client)
    ids = await background(app_client)
    job_id = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    draft = await start(app_client, job_id, language="en", template="modern")
    assert draft["status"] == "building" and draft["cv"] is None and draft["run_id"]

    await run_jobs(app_client)
    d = await detail(app_client, draft["id"])
    assert d["status"] == "review"
    cv, letter = d["cv"], d["letter"]
    for doc in (cv, letter):
        assert doc["render_status"] == "ready" and doc["errors"] == 0, doc["issues"]
    assert cv["content"]["template"] == "modern"
    exp = cv["content"]["experiences"][0]
    assert exp["company"] == "Acme" and exp["fact_id"] == ids["job"]
    assert exp["bullets"][0]["sources"] == [{"kind": "fact", "ref": ids["achievement"]}]
    run = (await app_client.get(f"/api/v1/runs/{draft['run_id']}")).json()
    assert run["status"] == "waiting_user"

    pdf = await app_client.get(f"/api/v1/application-drafts/{d['id']}/versions/{cv['id']}/pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline")

    # The user adds a skill they did not confirm, and claims the line was "generated".
    content = cv["content"]
    content["experiences"][0]["bullets"][0]["text"] += " on Kubernetes"
    resp = await app_client.put(
        f"/api/v1/application-drafts/{d['id']}/cv",
        json={"content": content},
        headers=csrf(app_client),
    )
    assert resp.status_code == 201, resp.text
    v2 = resp.json()
    assert v2["number"] == 2 and v2["edited"] and v2["render_status"] == "pending"
    bullet = v2["content"]["experiences"][0]["bullets"][0]
    assert bullet["origin"] == "edited"  # the server decides what it wrote, not the client
    assert [(i["code"], i["severity"]) for i in v2["issues"]] == [("unsupported_skill", "warning")]

    # Approving the version seen before the edit is refused.
    h = csrf(app_client)
    stale = {"cv_sha256": cv["content_sha256"], "letter_sha256": letter["content_sha256"]}
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve", json=stale, headers=h
    )
    assert resp.status_code == 409 and resp.json()["code"] == "VERSION_CHANGED"
    current = {"cv_sha256": v2["content_sha256"], "letter_sha256": letter["content_sha256"]}
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve", json=current, headers=h
    )
    assert resp.json()["code"] == "NOT_RENDERED"

    await run_jobs(app_client)  # renders version 2
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve", json=current, headers=h
    )
    assert resp.json()["code"] == "WARNINGS_NOT_ACKNOWLEDGED"
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve",
        json={**current, "acknowledge_warnings": True},
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    approved = resp.json()
    assert approved["status"] == "approved"
    assert approved["approved_cv_version_id"] == v2["id"]

    await run_jobs(app_client)  # the paused run finishes
    run = (await app_client.get(f"/api/v1/runs/{draft['run_id']}")).json()
    assert run["status"] == "succeeded"
    assert run["output"]["result"] == {"decision": "approve", "status": "approved"}

    # Approved documents are frozen until reopened.
    resp = await app_client.put(
        f"/api/v1/application-drafts/{d['id']}/cv", json={"content": content}, headers=h
    )
    assert resp.json()["code"] == "DRAFT_NOT_IN_REVIEW"
    resp = await app_client.post(f"/api/v1/application-drafts/{d['id']}/reopen", headers=h)
    assert resp.json()["status"] == "review" and resp.json()["approved_cv_version_id"] is None

    versions = await app_client.get(
        f"/api/v1/application-drafts/{d['id']}/versions", params={"kind": "cv"}
    )
    assert [v["number"] for v in versions.json()] == [2, 1]


async def test_changed_facts_and_errors_block_approval(app_client: AsyncClient) -> None:
    d, _, _ = await ready_draft(app_client)
    content = d["cv"]["content"]
    content["experiences"][0]["title"] = "Senior Data Engineer"  # not what the fact says
    v = (
        await app_client.put(
            f"/api/v1/application-drafts/{d['id']}/cv",
            json={"content": content},
            headers=csrf(app_client),
        )
    ).json()
    assert ("field_changed", "error") in [(i["code"], i["severity"]) for i in v["issues"]]
    await run_jobs(app_client)
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve",
        json={
            "cv_sha256": v["content_sha256"],
            "letter_sha256": d["letter"]["content_sha256"],
            "acknowledge_warnings": True,
        },
        headers=csrf(app_client),
    )
    assert resp.status_code == 409 and resp.json()["code"] == "HAS_ERRORS"


async def test_one_draft_per_job_and_replacing_it(app_client: AsyncClient) -> None:
    d, _, job_id = await ready_draft(app_client)
    resp = await app_client.post(
        f"/api/v1/jobs/{job_id}/application-draft", json={}, headers=csrf(app_client)
    )
    assert resp.status_code == 409 and resp.json()["code"] == "DRAFT_EXISTS"
    new = await start(app_client, job_id, language="fr", replace=True)
    assert new["id"] != d["id"] and new["language"] == "fr"
    listed = (await app_client.get("/api/v1/application-drafts", params={"job_id": job_id})).json()
    assert [x["id"] for x in listed] == [new["id"]]
    await run_jobs(app_client)
    old_run = (await app_client.get(f"/api/v1/runs/{d['run_id']}")).json()
    assert old_run["status"] == "succeeded"
    assert old_run["output"]["result"]["status"] == "discarded"
    fr = await detail(app_client, new["id"])
    assert fr["letter"]["content"]["greeting"]["text"] == "Madame, Monsieur,"


async def test_failed_compile_is_recorded_and_retry_builds_again(app_client: AsyncClient) -> None:
    await register(app_client)
    await background(app_client)
    job_id = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    compiler = app_client.container.builder.compiler  # type: ignore[attr-defined]
    compiler.fail_next = "COMPILE_TIMEOUT"
    draft = await start(app_client, job_id)
    await run_jobs(app_client)
    d = await detail(app_client, draft["id"])
    # The CV failed to compile; the letter still compiled; the draft is open for review, and
    # approval is refused until the CV renders.
    assert d["status"] == "review"
    assert d["cv"]["render_status"] == "failed" and d["cv"]["render_error"] == "COMPILE_TIMEOUT"
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/approve",
        json={
            "cv_sha256": d["cv"]["content_sha256"],
            "letter_sha256": d["letter"]["content_sha256"],
        },
        headers=csrf(app_client),
    )
    assert resp.json()["code"] == "NOT_RENDERED"
    resp = await app_client.post(
        f"/api/v1/application-drafts/{d['id']}/retry", headers=csrf(app_client)
    )
    assert resp.json()["code"] == "DRAFT_NOT_FAILED"
    # Saving the same content again renders it again.
    resp = await app_client.put(
        f"/api/v1/application-drafts/{d['id']}/cv",
        json={"content": d["cv"]["content"]},
        headers=csrf(app_client),
    )
    assert resp.status_code == 201 and resp.json()["id"] == d["cv"]["id"]
    assert resp.json()["render_status"] == "pending"
    await run_jobs(app_client)
    assert (await detail(app_client, d["id"]))["cv"]["render_status"] == "ready"


async def test_a_skill_the_job_wants_but_the_user_lacks_stays_out(app_client: AsyncClient) -> None:
    await register(app_client)
    await background(app_client)
    job_id = await paste(app_client, "Platform Engineer", "Kube Inc", PLATFORM_JOB, "Paris")
    draft = await start(app_client, job_id)
    await run_jobs(app_client)
    d = await detail(app_client, draft["id"])
    skills = [s["name"] for g in d["cv"]["content"]["skills"] for s in g["skills"]]
    assert "Kubernetes" not in skills and skills[0] == "Python"
    letter = " ".join(line["text"] for p in d["letter"]["content"]["paragraphs"] for line in p)
    assert "My background includes Python, which the role asks for." in letter
    assert "Kubernetes" not in letter


async def test_drafts_are_private(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    d, _, job_id = await ready_draft(alice)
    await register(bob)
    assert (await bob.get(f"/api/v1/application-drafts/{d['id']}")).status_code == 404
    pdf = f"/api/v1/application-drafts/{d['id']}/versions/{d['cv']['id']}/pdf"
    assert (await bob.get(pdf)).status_code == 404
    assert (await bob.get("/api/v1/application-drafts")).json() == []
    resp = await bob.post(f"/api/v1/jobs/{job_id}/application-draft", json={}, headers=csrf(bob))
    assert resp.status_code == 404
    resp = await bob.put(
        f"/api/v1/application-drafts/{d['id']}/cv",
        json={"content": d["cv"]["content"]},
        headers=csrf(bob),
    )
    assert resp.status_code == 404
