"""Documents through the API: upload, scan, text extraction, versions, download, delete."""

from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient

from careerpilot.documents.application.services import DocumentService
from careerpilot.documents.domain.documents import ScanStatus
from careerpilot.documents.domain.files import MAX_FILE_BYTES
from tests import samples
from tests.conftest import DbFixture
from tests.fakes import FakeScanner
from tests.helpers import csrf, register, run_jobs

pytestmark = pytest.mark.integration


def documents(client: AsyncClient) -> DocumentService:
    return client.container.documents  # type: ignore[attr-defined, no-any-return]


def scanner(client: AsyncClient) -> FakeScanner:
    return documents(client).scanner  # type: ignore[return-value]


async def upload(
    client: AsyncClient,
    content: bytes,
    *,
    kind: str = "cv",
    filename: str = "cv.pdf",
    title: str | None = None,
    expect: int = 201,
) -> dict[str, Any]:
    data = {"kind": kind} | ({"title": title} if title else {})
    resp = await client.post(
        "/api/v1/documents",
        files={"file": (filename, content, "application/octet-stream")},
        data=data,
        headers=csrf(client),
    )
    assert resp.status_code == expect, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def test_upload_scan_extract_download(app_client: AsyncClient, test_db: DbFixture) -> None:
    await register(app_client)
    doc = await upload(app_client, samples.pdf(), filename="../Grace CV.exe", title="My CV")
    v = doc["current"]
    assert doc["title"] == "My CV" and doc["kind"] == "cv"
    assert v["filename"] == "Grace CV.pdf" and v["media_type"] == "application/pdf"
    assert (v["scan_status"], v["text_status"], v["version_no"]) == ("pending", "pending", 1)

    base = f"/api/v1/documents/{doc['id']}/versions/{v['id']}"
    # Not usable before the scan: no download, no text.
    assert (await app_client.get(f"{base}/content")).json()["code"] == "DOCUMENT_NOT_READY"
    assert (await app_client.get(f"{base}/text")).status_code in (404, 409)

    await run_jobs(app_client)
    v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
    assert (v["scan_status"], v["scanned"], v["text_status"]) == ("clean", True, "done")
    assert v["text_chars"] > 20

    resp = await app_client.get(f"{base}/content")
    assert resp.status_code == 200 and resp.content == samples.pdf()
    assert resp.headers["content-disposition"].startswith('attachment; filename="Grace CV.pdf"')
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["content-security-policy"].startswith("sandbox")
    assert "no-store" in resp.headers["cache-control"]

    text = (await app_client.get(f"{base}/text")).json()["text"]
    assert "Senior software engineer" in text

    stored = list(Path(test_db.settings.storage_dir).rglob(f"{v['id']}/*"))
    assert sorted(p.name for p in stored) == ["content", "text.txt"]

    # Status changes reached the activity feed (the web app refreshes on them).
    statuses = [
        (e["payload"]["scan_status"], e["payload"]["text_status"])
        for e in (await app_client.get("/api/v1/activity")).json()
        if e["type"] == "document.status"
    ]
    assert set(statuses) >= {("pending", "pending"), ("clean", "pending"), ("clean", "done")}


async def test_versions_keep_the_document_kind(app_client: AsyncClient) -> None:
    await register(app_client)
    doc = await upload(app_client, samples.pdf())
    url = f"/api/v1/documents/{doc['id']}/versions"
    resp = await app_client.post(
        url, files={"file": ("cv.docx", samples.docx(), "x/y")}, headers=csrf(app_client)
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert [v["version_no"] for v in body["versions"]] == [2, 1]  # newest first
    assert body["current"]["version_no"] == 2 and body["current"]["filename"] == "cv.docx"

    # A CV stays a CV: an image is refused as a new version too.
    resp = await app_client.post(
        url, files={"file": ("x.png", samples.PNG, "image/png")}, headers=csrf(app_client)
    )
    assert resp.status_code == 422 and resp.json()["code"] == "FILE_TYPE_REFUSED"

    await run_jobs(app_client)
    listed = (await app_client.get("/api/v1/documents")).json()
    assert len(listed) == 1
    assert {v["text_status"] for v in listed[0]["versions"]} == {"done"}


async def test_refused_files(app_client: AsyncClient) -> None:
    await register(app_client)
    for content, kind, code in [
        (b"MZ\x90\x00executable", "other", "FILE_TYPE_REFUSED"),
        (samples.PNG, "cv", "FILE_TYPE_REFUSED"),
        (samples.docx_bomb(), "cv", "FILE_INVALID"),
        (b"", "cv", "FILE_EMPTY"),
        (b"%PDF-" + b"0" * MAX_FILE_BYTES, "cv", "FILE_TOO_LARGE"),
    ]:
        body = await upload(app_client, content, kind=kind, expect=422)
        assert body["code"] == code, code
    await upload(app_client, samples.pdf(), kind="passport", expect=422)
    assert (await app_client.get("/api/v1/documents")).json() == []


async def test_infected_file_is_deleted_and_blocked(
    app_client: AsyncClient, test_db: DbFixture
) -> None:
    await register(app_client)
    doc = await upload(app_client, samples.pdf(("Totally a CV", samples.EICAR_MARKER.decode())))
    await run_jobs(app_client)
    v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
    assert (v["scan_status"], v["text_status"]) == ("infected", "not_applicable")
    base = f"/api/v1/documents/{doc['id']}/versions/{v['id']}"
    resp = await app_client.get(f"{base}/content")
    assert resp.status_code == 409 and resp.json()["code"] == "DOCUMENT_BLOCKED"
    assert not list(Path(test_db.settings.storage_dir).rglob(f"{v['id']}/*"))


async def test_scanner_failure_blocks_the_file(app_client: AsyncClient) -> None:
    await register(app_client)
    scanner(app_client).fail = True
    try:
        doc = await upload(app_client, samples.pdf())
        await run_jobs(app_client)
    finally:
        scanner(app_client).fail = False
    v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
    assert (v["scan_status"], v["text_status"]) == ("failed", "not_applicable")
    base = f"/api/v1/documents/{doc['id']}/versions/{v['id']}"
    assert (await app_client.get(f"{base}/content")).json()["code"] == "DOCUMENT_BLOCKED"


async def test_scanner_outage_is_retried_then_fails_closed(app_client: AsyncClient) -> None:
    me = await register(app_client)
    user_id = UUID(me["id"])
    scanner(app_client).unavailable = True
    try:
        first = await upload(app_client, samples.pdf())
        second = await upload(app_client, samples.pdf(), filename="other.pdf")
        await run_jobs(app_client)  # both scans fail to reach the scanner: retried later
        connector = app_client.container.queue_app.connector  # type: ignore[attr-defined]
        scans = [j for j in connector.jobs.values() if j["task_name"] == "documents:scan"]
        assert [(j["status"], j["attempts"]) for j in scans] == [("todo", 1), ("todo", 1)]
        assert all(j["scheduled_at"] is not None for j in scans)
        for doc in (first, second):
            v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
            assert v["scan_status"] == "pending", v

        # The last retry gives up: the file is blocked, never let through unchecked.
        status = await documents(app_client).scan(
            user_id, UUID(second["current"]["id"]), last_attempt=True
        )
        assert status is ScanStatus.FAILED
    finally:
        scanner(app_client).unavailable = False

    # A retry after the outage succeeds.
    status = await documents(app_client).scan(
        user_id, UUID(first["current"]["id"]), last_attempt=False
    )
    assert status is ScanStatus.CLEAN
    await run_jobs(app_client)
    v = (await app_client.get(f"/api/v1/documents/{first['id']}")).json()["current"]
    assert (v["scan_status"], v["text_status"]) == ("clean", "done")
    v = (await app_client.get(f"/api/v1/documents/{second['id']}")).json()["current"]
    assert v["scan_status"] == "failed"


async def test_text_failure_is_reported(app_client: AsyncClient) -> None:
    await register(app_client)
    doc = await upload(app_client, samples.blank_pdf(), filename="scan.pdf")
    await run_jobs(app_client)
    v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
    assert (v["scan_status"], v["text_status"], v["text_error"]) == ("clean", "failed", "no_text")
    base = f"/api/v1/documents/{doc['id']}/versions/{v['id']}"
    assert (await app_client.get(f"{base}/content")).status_code == 200
    resp = await app_client.get(f"{base}/text")
    assert resp.status_code == 404 and resp.json()["code"] == "TEXT_NOT_AVAILABLE"


async def test_images_are_not_text_extracted(app_client: AsyncClient) -> None:
    await register(app_client)
    doc = await upload(app_client, samples.PNG, kind="certificate", filename="diploma.png")
    await run_jobs(app_client)
    v = (await app_client.get(f"/api/v1/documents/{doc['id']}")).json()["current"]
    assert (v["scan_status"], v["text_status"]) == ("clean", "not_applicable")


async def test_quota(app_client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from careerpilot.documents.application import services

    await register(app_client)
    monkeypatch.setattr(services, "USER_QUOTA_BYTES", len(samples.pdf()) * 2)
    await upload(app_client, samples.pdf())
    await upload(app_client, samples.pdf())
    body = await upload(app_client, samples.pdf(), expect=422)
    assert body["code"] == "QUOTA_EXCEEDED"


async def test_delete_removes_rows_and_bytes(app_client: AsyncClient, test_db: DbFixture) -> None:
    me = await register(app_client)
    doc = await upload(app_client, samples.pdf())
    await run_jobs(app_client)
    root = Path(test_db.settings.storage_dir) / "users" / me["id"] / "documents" / doc["id"]
    assert list(root.rglob("*"))

    resp = await app_client.delete(f"/api/v1/documents/{doc['id']}", headers=csrf(app_client))
    assert resp.status_code == 204
    assert (await app_client.get(f"/api/v1/documents/{doc['id']}")).status_code == 404
    assert (await app_client.get("/api/v1/documents")).json() == []
    assert not [p for p in root.rglob("*") if p.is_file()]
    again = await app_client.delete(f"/api/v1/documents/{doc['id']}", headers=csrf(app_client))
    assert again.status_code == 404


async def test_upload_requires_csrf_and_session(app_client: AsyncClient) -> None:
    files = {"file": ("cv.pdf", samples.pdf(), "application/pdf")}
    resp = await app_client.post("/api/v1/documents", files=files, data={"kind": "cv"})
    assert resp.status_code == 401
    await register(app_client)
    resp = await app_client.post("/api/v1/documents", files=files, data={"kind": "cv"})
    assert resp.status_code == 403
