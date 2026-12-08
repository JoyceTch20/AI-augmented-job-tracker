"""Tracking at the database level and through the API: every table is per user, rows cannot
point at another user's job or application, history is append-only, and another user's ids
answer 404."""

from typing import Any
from uuid import UUID, uuid4

import asyncpg
import pytest

from tests.conftest import DbFixture
from tests.helpers import csrf, register
from tests.integration.test_matching import DATA_JOB, paste

pytestmark = pytest.mark.integration

TABLES = ("applications", "application_events", "interviews", "application_notes")

INSERT_APP = (
    "insert into applications (id, user_id, posting_id, status, close_reason, created_at, "
    "updated_at, status_changed_at) values ($1, $2, $3, $4, $5, now(), now(), now())"
)
INSERT_NOTE = (
    "insert into application_notes (id, user_id, application_id, body, created_at, updated_at) "
    "values (gen_random_uuid(), $1, $2, 'x', now(), now())"
)
INSERT_EVENT = (
    "insert into application_events (id, user_id, application_id, from_status, to_status, actor, "
    "forced, reason, created_at) values (gen_random_uuid(), $1, $2, null, 'qualified', 'user', "
    "$3, $4, now())"
)


async def as_user(conn: asyncpg.Connection, user_id: str) -> None:
    await conn.execute("select set_config('app.user_id', $1, true)", user_id)


async def tracked(client: Any, company: str) -> tuple[str, dict[str, Any]]:
    job = await paste(client, "Data Engineer", company, DATA_JOB, "Paris, France")
    h = csrf(client)
    app = (await client.post(f"/api/v1/jobs/{job}/application", headers=h)).json()["application"]
    await client.post(f"/api/v1/applications/{app['id']}/notes", json={"body": "hi"}, headers=h)
    await client.post(
        f"/api/v1/applications/{app['id']}/interviews",
        json={"scheduled_at": "2030-01-01T10:00:00Z", "kind": "phone"},
        headers=h,
    )
    return job, app


async def test_tracking_tables_are_isolated(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    b = await register(bob)
    job, app = await tracked(alice, "Fintechly")
    await tracked(bob, "Other Co")

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for table in TABLES:
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        async with conn.transaction():
            await as_user(conn, a["id"])
            for table in TABLES:
                assert await conn.fetchval(f"select count(*) from {table}") == 1, table
        async with conn.transaction():
            await as_user(conn, b["id"])
            assert (
                await conn.fetchval(
                    "select count(*) from applications where id = $1", UUID(app["id"])
                )
                == 0
            )
            assert (
                await conn.execute(
                    "update applications set status = 'rejected' where id = $1", UUID(app["id"])
                )
                == "UPDATE 0"
            )
            assert (
                await conn.execute(
                    "delete from application_notes where application_id = $1", UUID(app["id"])
                )
                == "DELETE 0"
            )
            assert (
                await conn.execute(
                    "delete from interviews where application_id = $1", UUID(app["id"])
                )
                == "DELETE 0"
            )
        # An application on another user's job, a note on another user's application.
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_APP, uuid4(), UUID(b["id"]), UUID(job), "qualified", None)
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_NOTE, UUID(b["id"]), UUID(app["id"]))
        # A row for someone else is refused by the policy.
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with conn.transaction():
                await as_user(conn, b["id"])
                await conn.execute(INSERT_APP, uuid4(), UUID(a["id"]), UUID(job), "qualified", None)
        # One application per job; closed needs a reason (and only closed has one).
        with pytest.raises(asyncpg.UniqueViolationError):
            async with conn.transaction():
                await as_user(conn, a["id"])
                await conn.execute(INSERT_APP, uuid4(), UUID(a["id"]), UUID(job), "qualified", None)
        for status, reason in (("closed", None), ("submitted", "withdrew")):
            with pytest.raises(asyncpg.CheckViolationError):
                async with conn.transaction():
                    await as_user(conn, b["id"])
                    await conn.execute(
                        "update applications set status = $1, close_reason = $2", status, reason
                    )
        # A forced event needs a reason.
        with pytest.raises(asyncpg.CheckViolationError):
            async with conn.transaction():
                await as_user(conn, a["id"])
                await conn.execute(INSERT_EVENT, UUID(a["id"]), UUID(app["id"]), True, None)
        # History is append-only; applications are closed, not deleted.
        for sql in (
            "update application_events set reason = 'x'",
            "delete from application_events",
            "delete from applications",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                async with conn.transaction():
                    await as_user(conn, a["id"])
                    await conn.execute(sql)
    finally:
        await conn.close()


async def test_other_users_ids_are_not_found(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    _, app = await tracked(alice, "Fintechly")
    full = (await alice.get(f"/api/v1/applications/{app['id']}")).json()
    note_id, interview_id = full["notes"][0]["id"], full["interviews"][0]["id"]
    h = csrf(bob)
    base = f"/api/v1/applications/{app['id']}"
    for method, url, body in (
        ("GET", base, None),
        ("GET", f"{base}/package", None),
        ("POST", f"{base}/status", {"status": "closed", "close_reason": "other"}),
        ("POST", f"{base}/submission", {"documents_used": "own"}),
        ("POST", f"{base}/notes", {"body": "x"}),
        ("POST", f"{base}/interviews", {"scheduled_at": "2030-01-01T10:00:00Z", "kind": "hr"}),
        ("PATCH", f"/api/v1/notes/{note_id}", {"body": "x"}),
        ("DELETE", f"/api/v1/notes/{note_id}", None),
        ("PATCH", f"/api/v1/interviews/{interview_id}", {"outcome": "failed"}),
        ("DELETE", f"/api/v1/interviews/{interview_id}", None),
    ):
        resp = await bob.request(method, url, json=body, headers=h)
        assert resp.status_code == 404, (method, url, resp.text)
    assert (await bob.get("/api/v1/applications")).json() == []
    assert (await bob.get("/api/v1/interviews/upcoming")).json() == []
    stats = (await bob.get("/api/v1/applications/stats")).json()
    assert stats["total"] == 0
    # Alice's data is untouched.
    full = (await alice.get(f"/api/v1/applications/{app['id']}")).json()
    assert full["status"] == "qualified" and len(full["notes"]) == 1
