"""Application tracking through the API: following the draft, statuses, submission with proof,
interviews, notes, the package and statistics."""

from typing import Any

import asyncpg
import pytest
from httpx import AsyncClient

from tests import samples
from tests.helpers import csrf, register, run_jobs
from tests.integration.test_builder import background, detail, ready_draft, start
from tests.integration.test_documents import upload
from tests.integration.test_matching import DATA_JOB, paste

pytestmark = pytest.mark.integration
API = "/api/v1"


async def app_for(client: AsyncClient, job_id: str) -> dict[str, Any]:
    resp = await client.get(f"{API}/applications", params={"job_id": job_id})
    assert resp.status_code == 200, resp.text
    items: list[dict[str, Any]] = resp.json()
    assert len(items) == 1, items
    return items[0]


async def get(client: AsyncClient, app_id: str) -> dict[str, Any]:
    resp = await client.get(f"{API}/applications/{app_id}")
    assert resp.status_code == 200, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def move(client: AsyncClient, app_id: str, expect: int = 200, **body: Any) -> Any:
    resp = await client.post(f"{API}/applications/{app_id}/status", json=body, headers=csrf(client))
    assert resp.status_code == expect, resp.text
    return resp.json()


async def approve(client: AsyncClient, d: dict[str, Any]) -> None:
    resp = await client.post(
        f"{API}/application-drafts/{d['id']}/approve",
        json={
            "cv_sha256": d["cv"]["content_sha256"],
            "letter_sha256": d["letter"]["content_sha256"],
        },
        headers=csrf(client),
    )
    assert resp.status_code == 200, resp.text


async def test_application_follows_the_draft(app_client: AsyncClient) -> None:
    d, _, job_id = await ready_draft(app_client)
    app = await app_for(app_client, job_id)
    assert app["status"] == "awaiting_user_validation"
    assert app["job"]["company"] == "Fintechly"
    assert "submitted" not in app["next_moves"] and app["can_submit"]

    await approve(app_client, d)
    full = await get(app_client, app["id"])
    assert full["status"] == "ready_to_apply"
    assert full["draft"]["status"] == "approved"
    assert full["draft"]["cv"]["version_id"] == d["cv"]["id"]
    assert full["draft"]["cv"]["pdf_ready"] and len(full["draft"]["cv"]["pdf_sha256"]) == 64
    history = [(e["from_status"], e["to_status"], e["actor"]) for e in full["history"]]
    assert history == [
        (None, "qualified", "user"),
        ("qualified", "documents_generated", "agent:builder"),
        ("documents_generated", "awaiting_user_validation", "agent:builder"),
        ("awaiting_user_validation", "ready_to_apply", "agent:builder"),
    ]

    # Reopening the draft sends the application back for review; discarding to qualified.
    h = csrf(app_client)
    assert (
        await app_client.post(f"{API}/application-drafts/{d['id']}/reopen", headers=h)
    ).status_code == 200
    assert (await get(app_client, app["id"]))["status"] == "awaiting_user_validation"
    assert (
        await app_client.post(f"{API}/application-drafts/{d['id']}/discard", headers=h)
    ).status_code == 200
    full = await get(app_client, app["id"])
    assert full["status"] == "qualified" and full["draft"] is None


async def test_manual_journey_to_an_offer(app_client: AsyncClient) -> None:
    d, _, job_id = await ready_draft(app_client)
    await approve(app_client, d)
    app = await app_for(app_client, job_id)

    # The package: method, documents, answers from the profile, checklist.
    pkg = (await app_client.get(f"{API}/applications/{app['id']}/package")).json()
    assert pkg["draft"]["status"] == "approved"
    answers = {a["key"]: a for a in pkg["answers"]}
    assert answers["full_name"]["value"] == "Dana Martin"
    assert answers["phone"]["value"] is None  # not in the profile: not guessed
    checks = {c["key"]: c["done"] for c in pkg["checklist"]}
    assert checks["documents"] and not checks["submitted"]
    assert pkg["method"]["method"] in {"unknown", "external_form"} and pkg["instructions"]

    # Submitting through the status endpoint is refused: the submission records what was used.
    resp = await move(app_client, app["id"], expect=409, status="submitted")
    assert resp["code"] == "USE_SUBMISSION"

    # Proof must be an evidence document of yours.
    cv_doc = await upload(app_client, samples.PNG, kind="certificate", filename="x.png")
    h = csrf(app_client)
    sub = f"{API}/applications/{app['id']}/submission"
    resp = await app_client.post(
        sub,
        json={"documents_used": "approved_draft", "evidence_document_id": cv_doc["id"]},
        headers=h,
    )
    assert resp.status_code == 422 and resp.json()["code"] == "NOT_EVIDENCE"
    proof = await upload(app_client, samples.PNG, kind="evidence", filename="confirmation.png")
    resp = await app_client.post(
        sub,
        json={
            "documents_used": "approved_draft",
            "evidence_document_id": proof["id"],
            "note": "Applied on the company site",
        },
        headers=h,
    )
    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["warnings"] == []
    submitted = out["application"]
    assert submitted["status"] == "submitted" and submitted["submitted_at"]
    assert submitted["submitted_draft_id"] == d["id"]
    assert submitted["evidence_document_id"] == proof["id"]

    # Submitting twice is refused.
    resp = await app_client.post(sub, json={"documents_used": "own"}, headers=h)
    assert resp.status_code == 409 and resp.json()["code"] == "TRANSITION_NOT_ALLOWED"

    # An interview moves a submitted application to "interview" by itself.
    resp = await app_client.post(
        f"{API}/applications/{app['id']}/interviews",
        json={
            "scheduled_at": "2030-03-02T10:00:00+01:00",
            "kind": "video",
            "duration_minutes": 45,
            "interviewers": [{"name": "Sam Lee", "role": "Engineering manager"}],
        },
        headers=h,
    )
    assert resp.status_code == 201, resp.text
    interview = resp.json()
    assert (await get(app_client, app["id"]))["status"] == "interview"
    upcoming = (await app_client.get(f"{API}/interviews/upcoming")).json()
    assert [u["interview"]["id"] for u in upcoming] == [interview["id"]]
    assert upcoming[0]["job"]["company"] == "Fintechly"

    resp = await app_client.patch(
        f"{API}/interviews/{interview['id']}",
        json={"outcome": "passed", "notes": "Good talk about Airflow"},
        headers=h,
    )
    assert resp.status_code == 200 and resp.json()["outcome"] == "passed"
    assert (await app_client.get(f"{API}/interviews/upcoming")).json() == []

    # Notes.
    resp = await app_client.post(
        f"{API}/applications/{app['id']}/notes",
        json={"body": "  Ask about remote days  "},
        headers=h,
    )
    assert resp.status_code == 201
    note = resp.json()
    assert note["body"] == "Ask about remote days"
    resp = await app_client.patch(f"{API}/notes/{note['id']}", json={"body": "Asked"}, headers=h)
    assert resp.json()["body"] == "Asked"
    resp = await app_client.post(
        f"{API}/applications/{app['id']}/notes", json={"body": "   "}, headers=h
    )
    assert resp.status_code == 422

    # Offer, then closing needs a reason.
    await move(app_client, app["id"], status="offer_received")
    resp = await move(app_client, app["id"], expect=422, status="closed")
    assert resp["code"] == "CLOSE_REASON_REQUIRED"
    final = await move(app_client, app["id"], status="closed", close_reason="accepted_offer")
    assert final["status"] == "closed" and final["close_reason"] == "accepted_offer"
    assert final["next_moves"] == [] and not final["can_submit"]
    assert [n["body"] for n in final["notes"]] == ["Asked"]

    # Statistics come from the history.
    stats = (await app_client.get(f"{API}/applications/stats")).json()
    funnel = {f["status"]: f["count"] for f in stats["funnel"]}
    assert funnel == {
        "qualified": 1,
        "ready_to_apply": 1,
        "submitted": 1,
        "interview": 1,
        "offer_received": 1,
    }
    assert stats["response_rate"] == 1.0 and stats["open"] == 0

    # The audit trail has the submission, without the note or file name.
    audit = (await app_client.get(f"{API}/me/audit")).json()
    marked = [a for a in audit if a["action"] == "application.marked_submitted"]
    assert len(marked) == 1 and marked[0]["target_id"] == app["id"]


async def test_track_and_apply_with_own_documents(app_client: AsyncClient) -> None:
    await register(app_client)
    job_id = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    h = csrf(app_client)
    resp = await app_client.post(f"{API}/jobs/{job_id}/application", headers=h)
    assert resp.status_code == 201 and resp.json()["created"]
    app = resp.json()["application"]
    assert app["status"] == "qualified"
    again = await app_client.post(f"{API}/jobs/{job_id}/application", headers=h)
    assert again.status_code == 200 and not again.json()["created"]
    assert again.json()["application"]["id"] == app["id"]

    sub = f"{API}/applications/{app['id']}/submission"
    resp = await app_client.post(sub, json={"documents_used": "approved_draft"}, headers=h)
    assert resp.status_code == 409 and resp.json()["code"] == "DRAFT_NOT_APPROVED"
    resp = await app_client.post(
        sub, json={"documents_used": "own", "submitted_at": "2999-01-01T00:00:00Z"}, headers=h
    )
    assert resp.status_code == 422 and resp.json()["code"] == "DATE_IN_FUTURE"
    resp = await app_client.post(
        sub, json={"documents_used": "own", "submitted_at": "2026-11-30T09:00:00Z"}, headers=h
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["application"]["submitted_at"].startswith("2026-11-30")

    # A move outside the table needs force and a reason, and is recorded as forced.
    resp = await move(app_client, app["id"], expect=409, status="qualified")
    assert resp["code"] == "TRANSITION_NOT_ALLOWED"
    resp = await move(app_client, app["id"], expect=422, status="qualified", force=True)
    assert resp["code"] == "REASON_REQUIRED"
    full = await move(
        app_client, app["id"], status="qualified", force=True, reason="Marked by mistake"
    )
    last = full["history"][-1]
    assert last["forced"] and last["reason"] == "Marked by mistake" and last["actor"] == "user"
    audit = (await app_client.get(f"{API}/me/audit")).json()
    assert any(a["action"] == "application.status_forced" for a in audit)

    # A draft started later picks the application up where it is.
    await background(app_client)
    draft = await start(app_client, job_id)
    await run_jobs(app_client)
    assert (await detail(app_client, draft["id"]))["status"] == "review"
    assert (await get(app_client, app["id"]))["status"] == "awaiting_user_validation"


async def test_draft_does_not_move_a_submitted_application(app_client: AsyncClient) -> None:
    await register(app_client)
    await background(app_client)
    job_id = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    h = csrf(app_client)
    app = (await app_client.post(f"{API}/jobs/{job_id}/application", headers=h)).json()[
        "application"
    ]
    resp = await app_client.post(
        f"{API}/applications/{app['id']}/submission", json={"documents_used": "own"}, headers=h
    )
    assert resp.status_code == 200
    draft = await start(app_client, job_id)
    await run_jobs(app_client)
    assert (await detail(app_client, draft["id"]))["status"] == "review"
    full = await get(app_client, app["id"])
    assert full["status"] == "submitted"
    assert [e["actor"] for e in full["history"]] == ["user", "user"]


async def test_filters_and_unknown_ids(app_client: AsyncClient) -> None:
    await register(app_client)
    h = csrf(app_client)
    a = await paste(app_client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    b = await paste(app_client, "Analyst", "Bankly", DATA_JOB, "Lyon, France")
    for job in (a, b):
        assert (
            await app_client.post(f"{API}/jobs/{job}/application", headers=h)
        ).status_code == 201
    b_app = await app_for(app_client, b)
    await move(app_client, b_app["id"], status="closed", close_reason="not_applying")
    open_apps = (await app_client.get(f"{API}/applications", params={"open": "true"})).json()
    assert [x["job"]["company"] for x in open_apps] == ["Fintechly"]
    closed = (await app_client.get(f"{API}/applications", params={"status": "closed"})).json()
    assert [x["job"]["company"] for x in closed] == ["Bankly"]

    missing = "00000000-0000-7000-8000-000000000000"
    assert (await app_client.get(f"{API}/applications/{missing}")).status_code == 404
    assert (
        await app_client.post(f"{API}/jobs/{missing}/application", headers=h)
    ).status_code == 404
    resp = await app_client.patch(f"{API}/notes/{missing}", json={"body": "x"}, headers=h)
    assert resp.status_code == 404
    assert (await app_client.delete(f"{API}/interviews/{missing}", headers=h)).status_code == 404
    # Mutations need the CSRF header.
    assert (await app_client.post(f"{API}/jobs/{a}/application")).status_code == 403


async def test_tracking_a_job_with_a_draft_starts_at_the_draft(app_client: AsyncClient) -> None:
    d, _, job_id = await ready_draft(app_client)
    await approve(app_client, d)
    # The application already exists (the build created it); tracking again returns it.
    resp = await app_client.post(f"{API}/jobs/{job_id}/application", headers=csrf(app_client))
    assert resp.status_code == 200 and resp.json()["application"]["status"] == "ready_to_apply"


async def test_tracking_after_the_draft_catches_up(app_client: AsyncClient, test_db: Any) -> None:
    """A draft made before tracking existed (no listener ran): tracking syncs at once."""
    _, _, job_id = await ready_draft(app_client)
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        await conn.execute("delete from applications")  # as if built before Phase 5
    finally:
        await conn.close()
    resp = await app_client.post(f"{API}/jobs/{job_id}/application", headers=csrf(app_client))
    assert resp.status_code == 201
    assert resp.json()["application"]["status"] == "awaiting_user_validation"
