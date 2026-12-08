"""Your data: export (complete, nothing secret, nobody else's), account deletion (confirmed,
total, irreversible), and the integrations overview (ADR-0016)."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from httpx import AsyncClient

from careerpilot.account.domain.datamap import EXPORTED, NOT_EXPORTED
from tests import samples
from tests.conftest import DbFixture
from tests.helpers import PASSWORD, csrf, register, run_jobs
from tests.integration.test_builder import background, start
from tests.integration.test_documents import upload
from tests.integration.test_matching import DATA_JOB, paste

pytestmark = pytest.mark.integration
API = "/api/v1"


async def test_data_map_covers_every_user_table(test_db: DbFixture) -> None:
    """A new table with a user_id column must be exported or explicitly left out."""
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        tables = {
            r["table_name"]
            for r in await conn.fetch(
                "select table_name from information_schema.columns "
                "where table_schema = 'public' and column_name = 'user_id'"
            )
        }
        columns = {
            (r["table_name"], r["column_name"])
            for r in await conn.fetch(
                "select table_name, column_name from information_schema.columns "
                "where table_schema = 'public'"
            )
        }
    finally:
        await conn.close()
    missing = tables - set(EXPORTED) - set(NOT_EXPORTED)
    assert not missing, f"add these tables to account.domain.datamap: {sorted(missing)}"
    for table, hidden in EXPORTED.items():
        for column in hidden:  # a renamed column would silently start being exported
            assert (table, column) in columns, (table, column)


async def a_full_account(client: AsyncClient) -> dict[str, Any]:
    user = await register(client)
    await background(client)
    job_id = await paste(client, "Data Engineer", "Fintechly", DATA_JOB, "Paris, France")
    draft = await start(client, job_id)
    await run_jobs(client)
    proof = await upload(client, samples.PNG, kind="evidence", filename="my proof!.png")
    apps = (await client.get(f"{API}/applications", params={"job_id": job_id})).json()
    await client.post(
        f"{API}/applications/{apps[0]['id']}/notes", json={"body": "Call Sam"}, headers=csrf(client)
    )
    return {"user": user, "job_id": job_id, "draft": draft, "proof": proof, "app": apps[0]}


async def test_export_is_complete_and_has_no_secrets(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    mine = await a_full_account(alice)
    await a_full_account(bob)

    resp = await alice.get(f"{API}/me/export")
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"] == "application/zip"
    assert resp.headers["content-disposition"].startswith(
        'attachment; filename="careerpilot-export-'
    )
    assert resp.headers["cache-control"] == "no-store"
    zf = zipfile.ZipFile(io.BytesIO(resp.content))
    names = zf.namelist()
    data = json.loads(zf.read("data.json"))
    tables = data["tables"]
    assert set(tables) == set(EXPORTED)
    assert [u["email"] for u in tables["users"]] == [mine["user"]["email"]]
    assert {a["id"] for a in tables["applications"]} == {mine["app"]["id"]}
    assert [n["body"] for n in tables["application_notes"]] == ["Call Sam"]
    assert len(tables["facts"]) >= 5 and tables["profiles"][0]["data"]["first_name"] == "Dana"
    assert len(tables["sessions"]) == 1 and len(tables["draft_versions"]) == 2

    # Nothing secret, nothing of Bob's.
    raw = zf.read("data.json").decode()
    for secret in (
        "password_hash",
        "token_hash",
        "csrf_hash",
        "storage_key",
        "pdf_key",
        "prev_hash",
    ):
        assert f'"{secret}"' not in raw, secret
    me = mine["user"]["id"]
    for table, rows in tables.items():
        for row in rows:
            assert row.get("user_id", row.get("id")) == me, (table, row)

    # Files: the clean upload (with a safe name) and both draft PDFs.
    proof = [n for n in names if n.startswith(f"files/documents/{mine['proof']['id']}/")]
    assert proof == [f"files/documents/{mine['proof']['id']}/v1-my_proof.png"]
    assert zf.read(proof[0]) == samples.PNG
    pdfs = [n for n in names if n.startswith(f"files/drafts/{mine['draft']['id']}/")]
    assert sorted(pdfs) == [
        f"files/drafts/{mine['draft']['id']}/cv-v1.pdf",
        f"files/drafts/{mine['draft']['id']}/letter-v1.pdf",
    ]
    assert all(zf.read(p).startswith(b"%PDF") for p in pdfs)
    assert "README.txt" in names

    audit = (await alice.get(f"{API}/me/audit")).json()
    assert any(a["action"] == "account.exported" for a in audit)


async def test_export_is_rate_limited(app_client: AsyncClient) -> None:
    await register(app_client)
    for _ in range(5):
        assert (await app_client.get(f"{API}/me/export")).status_code == 200
    resp = await app_client.get(f"{API}/me/export")
    assert resp.status_code == 429 and resp.json()["code"] == "RATE_LIMITED"


async def count_rows(dsn: str, user_id: str) -> dict[str, int]:
    conn = await asyncpg.connect(dsn)
    try:
        out = {}
        for table in EXPORTED:
            column = "id" if table == "users" else "user_id"
            out[table] = await conn.fetchval(
                f'select count(*) from "{table}" where "{column}" = $1',
                UUID(user_id),
            )
        out["checkpoints"] = await conn.fetchval(
            "select count(*) from langgraph.checkpoints c where c.thread_id in "
            "(select id::text from workflow_runs where user_id = $1)",
            UUID(user_id),
        )
        return out
    finally:
        await conn.close()


async def test_delete_account(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    mine = await a_full_account(alice)
    theirs = await a_full_account(bob)
    me = mine["user"]["id"]
    before = await count_rows(test_db.admin_dsn, me)
    assert before["facts"] > 0 and before["applications"] == 1 and before["workflow_runs"] == 1
    storage = Path(test_db.settings.storage_dir) / "users" / me
    assert storage.exists()

    h = csrf(alice)
    body = {"confirm_email": mine["user"]["email"]}
    resp = await alice.post(f"{API}/me/deletion", json=body, headers=h)
    assert resp.status_code == 403 and resp.json()["code"] == "REAUTH_REQUIRED"
    assert (
        await alice.post(f"{API}/auth/reauth", json={"password": PASSWORD}, headers=h)
    ).status_code in (200, 204)
    resp = await alice.post(
        f"{API}/me/deletion", json={"confirm_email": "other@example.com"}, headers=h
    )
    assert resp.status_code == 422 and resp.json()["code"] == "CONFIRMATION_MISMATCH"
    assert (await alice.get(f"{API}/me")).status_code == 200  # nothing happened yet

    resp = await alice.post(
        f"{API}/me/deletion", json={"confirm_email": mine["user"]["email"].upper()}, headers=h
    )
    assert resp.status_code == 204, resp.text
    assert (await alice.get(f"{API}/me")).status_code == 401
    login = await alice.post(
        f"{API}/auth/login", json={"email": mine["user"]["email"], "password": PASSWORD}
    )
    assert login.status_code == 401

    after = await count_rows(test_db.admin_dsn, me)
    left = {t: n for t, n in after.items() if n and t != "audit_log"}
    assert left == {}, left
    assert not storage.exists()
    # The audit log keeps its rows, under an id that no longer leads to anyone.
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        actions = [
            r["action"]
            for r in await conn.fetch(
                "select action from audit_log where user_id = $1 order by id", UUID(me)
            )
        ]
    finally:
        await conn.close()
    assert actions[-2:] == ["account.closed", "account.deleted"]

    # Bob is untouched.
    others = await count_rows(test_db.admin_dsn, theirs["user"]["id"])
    assert others["applications"] == 1 and others["facts"] > 0 and others["checkpoints"] > 0
    assert (await bob.get(f"{API}/applications/{theirs['app']['id']}")).status_code == 200


async def test_purge_function_guards(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    b = await register(bob)
    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        # Not the current tenant.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
                await conn.execute("select purge_user($1)", UUID(a["id"]))
        # The current tenant, but the account is not closed.
        with pytest.raises(asyncpg.ObjectNotInPrerequisiteStateError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", a["id"])
                await conn.execute("select purge_user($1)", UUID(a["id"]))
        # No tenant at all.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("select purge_user($1)", UUID(a["id"]))
        # The app role still cannot delete users directly.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await conn.execute("select set_config('app.user_id', $1, true)", a["id"])
                await conn.execute("delete from users where id = $1", UUID(a["id"]))
    finally:
        await conn.close()
    assert (await alice.get(f"{API}/me")).status_code == 200


async def test_integrations(app_client: AsyncClient) -> None:
    await register(app_client)
    resp = await app_client.get(f"{API}/settings/integrations")
    assert resp.status_code == 200
    items = {i["key"]: i for i in resp.json()}
    assert set(items) == {"google", "gmail", "ai", "pdf", "scanner"}
    assert items["google"]["state"] == "not_connected"
    assert items["gmail"]["state"] == "not_configured"
    raw = resp.text.lower()
    for leak in ("sk-ant", "/usr/", "/private/", "tectonic_bin", "secret"):
        assert leak not in raw, leak
