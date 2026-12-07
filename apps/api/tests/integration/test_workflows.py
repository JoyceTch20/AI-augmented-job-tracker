"""The Phase 0 exit criterion: a workflow pauses for an approval and resumes after the decision."""

from typing import Any
from uuid import UUID

import pytest
from httpx import AsyncClient

from careerpilot.orchestration.application.services import WorkflowService
from tests.helpers import csrf, register, run_jobs

pytestmark = pytest.mark.integration


async def _start(client: AsyncClient, message: str = "Bonjour") -> str:
    resp = await client.post(
        "/api/v1/runs",
        json={"workflow": "demo_approval", "input": {"message": message}},
        headers=csrf(client),
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "queued"
    return str(resp.json()["id"])


async def _decide(client: AsyncClient, approval_id: str, decision: str) -> None:
    shown = (await client.get(f"/api/v1/approvals/{approval_id}")).json()
    resp = await client.post(
        f"/api/v1/approvals/{approval_id}/decision",
        json={"decision": decision, "payload_sha256": shown["payload_sha256"]},
        headers=csrf(client),
    )
    assert resp.status_code == 200, resp.text


async def test_run_pauses_for_approval_then_completes(app_client: AsyncClient) -> None:
    await register(app_client)
    run_id = await _start(app_client, "Bonjour")
    await run_jobs(app_client)

    run = (await app_client.get(f"/api/v1/runs/{run_id}")).json()
    assert run["status"] == "waiting_user"
    approval_id = run["waiting_for"]["approval_id"]
    approval = (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()
    assert approval["status"] == "pending" and approval["payload"] == {"message": "Bonjour"}

    await _decide(app_client, approval_id, "approve")
    await run_jobs(app_client)

    run = (await app_client.get(f"/api/v1/runs/{run_id}")).json()
    assert run["status"] == "succeeded", run
    assert run["output"]["result"] == {"echo": "Bonjour", "delivered": False}
    nodes = [(s["node"], s["status"]) for s in run["steps"]]
    assert nodes == [
        ("prepare", "succeeded"),
        ("request_approval", "succeeded"),
        ("await_decision", "waiting"),
        ("await_decision", "succeeded"),
        ("execute", "succeeded"),
    ]
    assert (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()["status"] == "executed"
    # Exactly one approval was created even though a node re-ran on resume.
    assert len((await app_client.get("/api/v1/approvals")).json()) == 1

    statuses = [
        e["payload"]["status"]
        for e in (await app_client.get("/api/v1/activity")).json()
        if e["type"] == "run.status"
    ]
    assert statuses == ["queued", "running", "waiting_user", "running", "succeeded"]


async def test_rejection_completes_without_executing(app_client: AsyncClient) -> None:
    await register(app_client)
    run_id = await _start(app_client)
    await run_jobs(app_client)
    approval_id = (await app_client.get(f"/api/v1/runs/{run_id}")).json()["waiting_for"][
        "approval_id"
    ]

    await _decide(app_client, approval_id, "reject")
    await run_jobs(app_client)

    run = (await app_client.get(f"/api/v1/runs/{run_id}")).json()
    assert run["status"] == "succeeded"
    assert run["output"]["result"] == {"status": "rejected_by_user"}
    assert (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()["status"] == "rejected"


async def test_duplicate_delivery_is_ignored(app_client: AsyncClient) -> None:
    me = await register(app_client)
    run_id = await _start(app_client)
    await run_jobs(app_client)
    svc: WorkflowService = app_client.container.workflows  # type: ignore[attr-defined]
    # A second delivery of the same job must not start the graph again.
    await svc.execute(UUID(me["id"]), UUID(run_id))
    assert len((await app_client.get("/api/v1/approvals")).json()) == 1
    assert (await app_client.get(f"/api/v1/runs/{run_id}")).json()["status"] == "waiting_user"


async def test_cancelled_run_is_not_resumed(app_client: AsyncClient) -> None:
    await register(app_client)
    run_id = await _start(app_client)
    await run_jobs(app_client)
    approval_id = (await app_client.get(f"/api/v1/runs/{run_id}")).json()["waiting_for"][
        "approval_id"
    ]

    cancel = await app_client.post(f"/api/v1/runs/{run_id}/cancel", headers=csrf(app_client))
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancelled"
    await _decide(app_client, approval_id, "approve")
    await run_jobs(app_client)

    assert (await app_client.get(f"/api/v1/runs/{run_id}")).json()["status"] == "cancelled"
    # Approved but never executed: the run that would execute it was cancelled.
    assert (await app_client.get(f"/api/v1/approvals/{approval_id}")).json()["status"] == "approved"
    again = await app_client.post(f"/api/v1/runs/{run_id}/cancel", headers=csrf(app_client))
    assert again.status_code == 409


async def test_unknown_workflow_rejected(app_client: AsyncClient) -> None:
    await register(app_client)
    resp = await app_client.post(
        "/api/v1/runs", json={"workflow": "send_everything", "input": {}}, headers=csrf(app_client)
    )
    assert resp.status_code == 422


async def test_runs_are_tenant_isolated(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    run_id = await _start(alice)
    await run_jobs(alice)

    assert (await bob.get(f"/api/v1/runs/{run_id}")).status_code == 404
    assert (await bob.post(f"/api/v1/runs/{run_id}/cancel", headers=csrf(bob))).status_code == 404
    assert (await bob.get("/api/v1/runs")).json() == []
    assert all(
        e["payload"].get("run_id") != run_id for e in (await bob.get("/api/v1/activity")).json()
    )
