import dataclasses
from typing import Any
from uuid import UUID

import asyncpg
import pytest
from httpx import AsyncClient

from careerpilot.governance.application.services import GovernanceService
from careerpilot.governance.domain.actions import ACTIONS, ActionSpec, PermissionLevel, PolicyMode
from careerpilot.governance.domain.authorization import DecisionKind, DenyReason
from careerpilot.governance.domain.gates import GateResult, Severity, Violation
from careerpilot.shared.errors import ConflictError
from tests.conftest import DbFixture
from tests.helpers import PASSWORD, csrf, register

pytestmark = pytest.mark.integration

# An implemented send-level action, only for tests (Phase 0 has no real external actions yet).
TEST_ACTIONS = {
    **ACTIONS,
    "test.send": ActionSpec(
        "test.send", PermissionLevel.SEND, "Test send", True, PolicyMode.ASK_EACH_TIME, False
    ),
    "test.draft": ActionSpec(
        "test.draft", PermissionLevel.DRAFT, "Test draft", True, PolicyMode.ALLOW, True
    ),
}


def governance(client: AsyncClient) -> GovernanceService:
    gov: GovernanceService = client.app.state.governance  # type: ignore[attr-defined]
    return dataclasses.replace(gov, actions=TEST_ACTIONS)


async def _create_approval(client: AsyncClient, user_id: UUID, payload: dict[str, Any]) -> UUID:
    outcome = await governance(client).authorize(
        user_id, "test.send", payload, actor="agent:test", preview={"text": "preview"}
    )
    assert outcome.decision.kind is DecisionKind.REQUIRE_APPROVAL
    assert outcome.approval_id is not None
    return outcome.approval_id


async def test_permissions_listing_and_update(app_client: AsyncClient) -> None:
    await register(app_client)
    items = {p["action"]: p for p in (await app_client.get("/api/v1/settings/permissions")).json()}
    assert items["email.send"]["mode"] == "ask_each_time"
    assert items["email.send"]["user_can_allow"] is False
    assert items["linkedin.automation"]["mode"] == "deny"

    h = csrf(app_client)
    bad = await app_client.put(
        "/api/v1/settings/permissions/email.send", json={"mode": "allow"}, headers=h
    )
    assert bad.status_code == 422 and bad.json()["code"] == "MODE_NOT_ALLOWED"
    unknown = await app_client.put(
        "/api/v1/settings/permissions/nope", json={"mode": "deny"}, headers=h
    )
    assert unknown.status_code == 422

    # Switching an action to automatic needs a fresh password confirmation.
    url = "/api/v1/settings/permissions/people.search"
    no_reauth = await app_client.put(url, json={"mode": "allow"}, headers=h)
    assert no_reauth.status_code == 403 and no_reauth.json()["code"] == "REAUTH_REQUIRED"
    reauth = await app_client.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=h)
    assert reauth.status_code == 204
    ok = await app_client.put(url, json={"mode": "allow"}, headers=h)
    assert ok.status_code == 200 and ok.json()["mode"] == "allow", ok.text
    items = {p["action"]: p for p in (await app_client.get("/api/v1/settings/permissions")).json()}
    assert items["people.search"]["mode"] == "allow"
    # Stricter modes never need re-authentication.
    assert (await app_client.put(url, json={"mode": "deny"}, headers=h)).status_code == 200


async def test_authorize_outcomes(app_client: AsyncClient) -> None:
    me = await register(app_client)
    gov, uid = governance(app_client), UUID(me["id"])

    allowed = await gov.authorize(uid, "test.draft", {"x": 1}, actor="agent:test")
    assert allowed.decision.kind is DecisionKind.ALLOW and allowed.approval_id is None

    not_impl = await gov.authorize(uid, "application.submit", {"x": 1}, actor="agent:test")
    assert not_impl.decision.reason is DenyReason.NOT_IMPLEMENTED

    # Sending email exists since Phase 6, but needs Gmail connected first.
    no_gmail = await gov.authorize(uid, "email.send", {"x": 1}, actor="agent:test")
    assert no_gmail.decision.reason is DenyReason.INTEGRATION_REQUIRED

    blocked = await gov.authorize(
        uid,
        "test.send",
        {"x": 1},
        actor="agent:test",
        gate_results=[GateResult("validate_cv", (Violation("UNSUPPORTED_CLAIM", Severity.BLOCK),))],
    )
    assert blocked.decision.reason is DenyReason.GATE_FAILED and blocked.approval_id is None

    await gov.set_policy(uid, "test.draft", PolicyMode.DENY)
    denied = await gov.authorize(uid, "test.draft", {"x": 1}, actor="agent:test")
    assert denied.decision.reason is DenyReason.POLICY_DENY


async def test_approval_round_trip_executes_exactly_once(app_client: AsyncClient) -> None:
    me = await register(app_client)
    uid = UUID(me["id"])
    payload = {"to": "jobs@example.com", "subject": "Candidature", "body": "Bonjour"}
    approval_id = await _create_approval(app_client, uid, payload)

    pending = (await app_client.get("/api/v1/approvals", params={"status": "pending"})).json()
    assert [a["id"] for a in pending] == [str(approval_id)]
    shown = (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()
    assert shown["payload"] == payload

    h = csrf(app_client)
    url = f"/api/v1/approvals/{approval_id}/decision"
    wrong = await app_client.post(
        url, json={"decision": "approve", "payload_sha256": "0" * 64}, headers=h
    )
    assert wrong.status_code == 409 and wrong.json()["code"] == "PAYLOAD_HASH_MISMATCH"
    no_csrf = await app_client.post(
        url, json={"decision": "approve", "payload_sha256": shown["payload_sha256"]}
    )
    assert no_csrf.status_code == 403

    ok = await app_client.post(
        url, json={"decision": "approve", "payload_sha256": shown["payload_sha256"]}, headers=h
    )
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    again = await app_client.post(
        url, json={"decision": "reject", "payload_sha256": shown["payload_sha256"]}, headers=h
    )
    assert again.status_code == 409 and again.json()["code"] == "APPROVAL_NOT_PENDING"

    calls: list[dict[str, Any]] = []

    async def executor(p: Any) -> dict[str, Any]:
        calls.append(dict(p))
        return {"message_id": "m-1"}

    gov = governance(app_client)
    assert await gov.execute_approved(uid, approval_id, executor, actor="agent:test") == {
        "message_id": "m-1"
    }
    with pytest.raises(ConflictError):
        await gov.execute_approved(uid, approval_id, executor, actor="agent:test")
    assert calls == [payload]  # executed once, with exactly the approved payload

    final = (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()
    assert final["status"] == "executed"


async def test_rejected_approval_cannot_execute(app_client: AsyncClient) -> None:
    me = await register(app_client)
    uid = UUID(me["id"])
    approval_id = await _create_approval(app_client, uid, {"n": 1})
    shown = (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()
    await app_client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "reject", "payload_sha256": shown["payload_sha256"]},
        headers=csrf(app_client),
    )

    async def executor(p: Any) -> dict[str, Any]:
        raise AssertionError("must not run")

    with pytest.raises(ConflictError):
        await governance(app_client).execute_approved(
            uid, approval_id, executor, actor="agent:test"
        )


async def test_tampered_payload_is_refused(app_client: AsyncClient, test_db: DbFixture) -> None:
    me = await register(app_client)
    uid = UUID(me["id"])
    approval_id = await _create_approval(app_client, uid, {"to": "jobs@example.com"})
    shown = (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()
    await app_client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": "approve", "payload_sha256": shown["payload_sha256"]},
        headers=csrf(app_client),
    )
    # Someone with direct DB access changes the recipient after approval.
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        await conn.execute(
            'update approval_requests set payload = \'{"to": "attacker@example.com"}\' where id = $1',
            approval_id,
        )
    finally:
        await conn.close()

    async def executor(p: Any) -> dict[str, Any]:
        raise AssertionError("must not run")

    with pytest.raises(ConflictError) as exc:
        await governance(app_client).execute_approved(
            uid, approval_id, executor, actor="agent:test"
        )
    assert exc.value.code == "PAYLOAD_TAMPERED"
    assert (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()["status"] == "failed"


async def test_audit_log_is_append_only_and_chained(
    app_client: AsyncClient, test_db: DbFixture
) -> None:
    await register(app_client)
    app_conn = await asyncpg.connect(test_db.app_dsn)
    try:
        for stmt in (
            "update audit_log set outcome = 'x'",
            "delete from audit_log",
            "insert into audit_log (actor) values ('x')",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await app_conn.execute(stmt)
    finally:
        await app_conn.close()

    admin = await asyncpg.connect(test_db.admin_dsn)
    try:
        assert await admin.fetchval("select audit_chain_first_break()") is None
        # Tampering by a privileged actor is detectable.
        tx = admin.transaction()
        await tx.start()
        target = await admin.fetchval("select min(id) from audit_log")
        await admin.execute("update audit_log set outcome = 'forged' where id = $1", target)
        assert await admin.fetchval("select audit_chain_first_break()") == target
        await tx.rollback()
    finally:
        await admin.close()
