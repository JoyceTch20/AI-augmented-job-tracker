"""Outreach and mail connections are per user: in the database, a message cannot hang off
another user's application, and through the API another user's ids answer 404."""

from typing import Any
from uuid import uuid4

import asyncpg
import pytest

from tests.conftest import DbFixture
from tests.helpers import csrf, register
from tests.security.test_tracking_isolation import as_user, tracked

pytestmark = pytest.mark.integration
API = "/api/v1"

INSERT_MESSAGE = (
    "insert into outreach_messages (id, user_id, application_id, channel, language, body, "
    "status, created_at, updated_at) values ($1, $2, $3, 'linkedin_note', 'en', 'hi', 'draft', "
    "now(), now())"
)


async def message(client: Any, app_id: str) -> dict[str, Any]:
    resp = await client.post(
        f"{API}/applications/{app_id}/outreach",
        json={"channel": "email", "recipient_email": "a@b.example"},
        headers=csrf(client),
    )
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


async def test_outreach_tables_are_isolated(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    b = await register(bob)
    _, app_a = await tracked(alice, "Fintechly")
    _, app_b = await tracked(bob, "Other Co")
    await message(alice, app_a["id"])
    await message(bob, app_b["id"])
    a_id, b_id = a["id"], b["id"]

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for table in ("outreach_messages", "mail_connections"):
            async with conn.transaction():
                # No tenant: nothing visible.
                assert await conn.fetchval(f"select count(*) from {table}") == 0
        async with conn.transaction():
            await as_user(conn, a_id)
            rows = await conn.fetch("select user_id, application_id from outreach_messages")
            assert [(str(r["user_id"]), str(r["application_id"])) for r in rows] == [
                (a_id, app_a["id"])
            ]
            # Another user's rows cannot be touched.
            changed = await conn.execute(
                "update outreach_messages set body = 'x' where user_id = $1", b_id
            )
            assert changed == "UPDATE 0"
        # A message for someone else, or on someone else's application, is refused.
        with pytest.raises(asyncpg.PostgresError):
            async with conn.transaction():
                await as_user(conn, a_id)
                await conn.execute(INSERT_MESSAGE, uuid4(), b_id, app_b["id"])
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with conn.transaction():
                await as_user(conn, a_id)
                await conn.execute(INSERT_MESSAGE, uuid4(), a_id, app_b["id"])
    finally:
        await conn.close()


async def test_other_users_messages_answer_404(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    _, app_a = await tracked(alice, "Fintechly")
    m = await message(alice, app_a["id"])
    h = csrf(bob)

    calls = [
        bob.get(f"{API}/outreach/{m['id']}"),
        bob.get(f"{API}/outreach/{m['id']}/eml"),
        bob.patch(f"{API}/outreach/{m['id']}", json={"body": "x"}, headers=h),
        bob.delete(f"{API}/outreach/{m['id']}", headers=h),
        bob.post(f"{API}/outreach/{m['id']}/copied", headers=h),
        bob.post(f"{API}/outreach/{m['id']}/sent-manually", headers=h),
        bob.post(f"{API}/outreach/{m['id']}/send-request", headers=h),
        bob.post(f"{API}/outreach/{m['id']}/gmail-draft", headers=h),
        bob.post(f"{API}/outreach/{m['id']}/cancel", headers=h),
        bob.get(f"{API}/applications/{app_a['id']}/outreach"),
        bob.get(f"{API}/applications/{app_a['id']}/outreach/recipients"),
        bob.post(
            f"{API}/applications/{app_a['id']}/outreach", json={"channel": "email"}, headers=h
        ),
    ]
    for call in calls:
        resp = await call
        assert resp.status_code == 404, resp.text
    assert (await bob.get(f"{API}/outreach")).json() == []
    assert (await alice.get(f"{API}/outreach/{m['id']}")).json()["body"] == m["body"]
