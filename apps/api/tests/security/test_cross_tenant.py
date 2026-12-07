"""Tenant isolation: user B can never see or act on user A's data (API and database level)."""

from typing import Any
from uuid import UUID

import asyncpg
import pytest

from careerpilot.governance.domain.actions import PolicyMode
from tests.conftest import DbFixture
from tests.helpers import csrf, register
from tests.integration.test_governance import _create_approval, governance

pytestmark = pytest.mark.integration


async def test_api_isolation(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a = await register(alice)
    await register(bob)
    approval_id = await _create_approval(alice, UUID(a["id"]), {"to": "jobs@example.com"})
    payload_hash = (await alice.get(f"/api/v1/approvals/{approval_id}")).json()["payload_sha256"]

    # Bob sees nothing and gets 404 (not 403) for Alice's ids.
    assert (await bob.get("/api/v1/approvals")).json() == []
    assert (await bob.get(f"/api/v1/approvals/{approval_id}")).status_code == 404
    decision = await bob.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "approve", "payload_sha256": payload_hash},
        headers=csrf(bob),
    )
    assert decision.status_code == 404
    bob_audit = (await bob.get("/api/v1/me/audit")).json()
    assert all(e["approval_request_id"] != str(approval_id) for e in bob_audit)

    # Bob's CSRF token is useless with Alice's session.
    stolen = await alice.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "approve", "payload_sha256": payload_hash},
        headers=csrf(bob),
    )
    assert stolen.status_code == 403


async def test_rls_enforced_in_database(client_factory: Any, test_db: DbFixture) -> None:
    alice, bob = client_factory(), client_factory()
    a, b = await register(alice), await register(bob)
    await _create_approval(alice, UUID(a["id"]), {"n": 1})
    await governance(alice).set_policy(UUID(a["id"]), "people.search", PolicyMode.ALLOW)

    conn = await asyncpg.connect(test_db.app_dsn)
    try:
        # No tenant context: nothing visible.
        for table in ("approval_requests", "permission_policies", "audit_log"):
            assert await conn.fetchval(f"select count(*) from {table}") == 0, table
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            for table in ("approval_requests", "permission_policies"):
                assert await conn.fetchval(f"select count(*) from {table}") == 0, table
            # Writing a row for another tenant is refused by the policy's WITH CHECK.
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(
                    "insert into permission_policies (id, user_id, action, mode, created_at, updated_at) "
                    "values (gen_random_uuid(), $1, 'x', 'deny', now(), now())",
                    UUID(a["id"]),
                )
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", b["id"])
            # Forging audit entries for another user is refused by append_audit().
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(
                    "select append_audit($1, 'user', 'forged', null, null, 'success', null, null, '{}')",
                    UUID(a["id"]),
                )
        async with conn.transaction():
            await conn.execute("select set_config('app.user_id', $1, true)", a["id"])
            assert await conn.fetchval("select count(*) from approval_requests") == 1
    finally:
        await conn.close()
