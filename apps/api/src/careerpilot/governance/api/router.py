from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from careerpilot.governance.application.services import GovernanceService, PolicyView
from careerpilot.governance.domain.actions import PolicyMode
from careerpilot.governance.domain.approvals import Approval, ApprovalDecision, ApprovalStatus
from careerpilot.settings import Settings
from careerpilot.shared.api.auth import Principal, current_principal, require_recent_auth

router = APIRouter(tags=["governance"])
CurrentUser = Annotated[Principal, Depends(current_principal)]


def _gov(request: Request) -> GovernanceService:
    return cast(GovernanceService, request.app.state.governance)


class PolicyOut(BaseModel):
    action: str
    description: str
    level: str
    mode: PolicyMode
    user_can_allow: bool
    implemented: bool
    required_integration: str | None


class PolicyUpdateIn(BaseModel):
    mode: PolicyMode


class ApprovalOut(BaseModel):
    id: UUID
    action: str
    status: str
    payload: dict[str, Any]
    payload_sha256: str
    preview: dict[str, Any]
    created_at: datetime
    expires_at: datetime
    decided_at: datetime | None
    executed_at: datetime | None
    decision_note: str | None


class DecisionIn(BaseModel):
    decision: ApprovalDecision
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    note: str | None = Field(default=None, max_length=1000)


class AuditOut(BaseModel):
    id: int
    created_at: datetime
    actor: str
    action: str
    outcome: str
    target_type: str | None
    target_id: str | None
    approval_request_id: UUID | None


def _policy_out(v: PolicyView) -> PolicyOut:
    s = v.spec
    return PolicyOut(
        action=s.name,
        description=s.description,
        level=s.level.name.lower(),
        mode=v.mode,
        user_can_allow=s.user_can_allow,
        implemented=s.implemented,
        required_integration=s.required_integration,
    )


def _approval_out(a: Approval) -> ApprovalOut:
    return ApprovalOut(
        id=a.id,
        action=a.action,
        status=a.display_status(datetime.now(UTC)),
        payload=a.payload,
        payload_sha256=a.payload_sha256,
        preview=a.preview,
        created_at=a.created_at,
        expires_at=a.expires_at,
        decided_at=a.decided_at,
        executed_at=a.executed_at,
        decision_note=a.decision_note,
    )


@router.get("/settings/permissions")
async def list_permissions(request: Request, user: CurrentUser) -> list[PolicyOut]:
    return [_policy_out(v) for v in await _gov(request).list_policies(user.user_id)]


@router.put("/settings/permissions/{action}")
async def update_permission(
    action: str, body: PolicyUpdateIn, request: Request, user: CurrentUser
) -> PolicyOut:
    if _gov(request).check_policy_change(action, body.mode):
        # Letting CareerPilot act without asking is a sensitive change.
        settings = cast(Settings, request.app.state.settings)
        require_recent_auth(user, timedelta(minutes=settings.reauth_window_minutes))
    return _policy_out(await _gov(request).set_policy(user.user_id, action, body.mode))


@router.get("/approvals")
async def list_approvals(
    request: Request,
    user: CurrentUser,
    status: ApprovalStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ApprovalOut]:
    items = await _gov(request).list_approvals(user.user_id, status, limit)
    return [_approval_out(a) for a in items]


@router.get("/approvals/{approval_id}")
async def get_approval(approval_id: UUID, request: Request, user: CurrentUser) -> ApprovalOut:
    return _approval_out(await _gov(request).get_approval(user.user_id, approval_id))


@router.post("/approvals/{approval_id}/decision")
async def decide_approval(
    approval_id: UUID, body: DecisionIn, request: Request, user: CurrentUser
) -> ApprovalOut:
    approval = await _gov(request).decide_approval(
        user.user_id, approval_id, body.decision, body.payload_sha256, body.note
    )
    return _approval_out(approval)


@router.get("/me/audit")
async def my_audit_trail(
    request: Request, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[AuditOut]:
    records = await _gov(request).audit_trail(user.user_id, limit)
    return [
        AuditOut(
            id=r.id,
            created_at=r.created_at,
            actor=r.actor,
            action=r.action,
            outcome=r.outcome,
            target_type=r.target_type,
            target_id=r.target_id,
            approval_request_id=r.approval_request_id,
        )
        for r in records
    ]
