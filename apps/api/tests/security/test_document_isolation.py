"""Documents are private: other users can't list, read, download, version or delete them."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pytest

from tests import samples
from tests.conftest import DbFixture
from tests.helpers import csrf, register, run_jobs

pytestmark = pytest.mark.integration


async def _alice_document(alice: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    resp = await alice.post(
        "/api/v1/documents",
        files={"file": ("cv.pdf", samples.pdf(), "application/pdf")},
        data={"kind": "cv"},
        headers=csrf(alice),
    )
    assert resp.status_code == 201, resp.text
    await run_jobs(alice)
    doc = (await alice.get(f"/api/v1/documents/{resp.json()['id']}")).json()
    assert doc["current"]["text_status"] == "done"
    return doc, doc["current"]


async def test_api_isolation(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    doc, v = await _alice_document(alice)
    h = csrf(bob)
    base = f"/api/v1/documents/{doc['id']}"

    assert (await bob.get("/api/v1/documents")).json() == []
    assert (await bob.get(base)).status_code == 404
    assert (await bob.get(f"{base}/versions/{v['id']}/content")).status_code == 404
    assert (await bob.get(f"{base}/versions/{v['id']}/text")).status_code == 404
    resp = await bob.post(
        f"{base}/versions", files={"file": ("x.pdf", samples.pdf(), "application/pdf")}, headers=h
    )
    assert resp.status_code == 404
    assert (await bob.delete(base, headers=h)).status_code == 404

    # Bob's own document id with Alice's version id: still nothing.
    mine = await bob.post(
        "/api/v1/documents",
        files={"file": ("b.pdf", samples.pdf(), "application/pdf")},
        data={"kind": "cv"},
        headers=h,
    )
    await run_jobs(bob)
    crossed = f"/api/v1/documents/{mine.json()['id']}/versions/{v['id']}/content"
    assert (await bob.get(crossed)).status_code == 404

    # Alice's document, bytes and history are untouched; Bob's activity shows none of hers.
    assert (await alice.get(f"{base}/versions/{v['id']}/content")).content == samples.pdf()
    assert len((await alice.get(base)).json()["versions"]) == 1
    assert all(
        e["payload"].get("document_id") != doc["id"]
        for e in (await bob.get("/api/v1/activity")).json()
    )
    assert list(Path(test_db.settings.storage_dir).rglob(f"{v['id']}/content"))


async def test_database_enforces_isolation(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    b = await register(bob)
    doc, v = await _alice_document(alice)

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        # Without a user context, RLS hides every row.
        for table in ("documents", "document_versions"):
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table

        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            assert await conn.fetchval("select count(*) from documents") == 0
            updated = await conn.execute(
                "update document_versions set scan_status = 'clean' where id = $1", UUID(v["id"])
            )
            assert updated == "UPDATE 0"

        # Bob cannot attach a version to Alice's document, nor cite it as a fact's source:
        # the keys include the user id, and foreign key checks would otherwise bypass RLS.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into document_versions (id, document_id, user_id, version_no, "
                    "storage_key, filename, media_type, size_bytes, sha256, scan_status, "
                    "text_status, created_by, created_at) values (gen_random_uuid(), $1, $2, 9, "
                    "'users/x/documents/y/z/content', 'x.pdf', 'application/pdf', 1, $3, "
                    "'pending', 'pending', 'user', now())",
                    UUID(doc["id"]),
                    UUID(b["id"]),
                    "0" * 64,
                )
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute(
                    "insert into facts (id, user_id, kind, data, provenance, source_document_id, "
                    "created_at, updated_at) values (gen_random_uuid(), $1, 'skill', $2::jsonb, "
                    "'document_extracted', $3, now(), now())",
                    UUID(b["id"]),
                    json.dumps({"name": "Go"}),
                    UUID(doc["id"]),
                )
    finally:
        await conn.close()
