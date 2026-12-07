"""Governance use cases: the central AuthorizationService, approvals, permission policies, audit."""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

from careerpilot.governance.application.ports import (
    ApprovalRepository,
    AuditEntry,
    AuditLog,
    AuditRecord,
    IntegrationStatus,
    PolicyRepository,
    UsageCaps,
)
from careerpilot.governance.domain.actions import ACTIONS, ActionSpec, PolicyMode
from careerpilot.governance.domain.approvals import Approval, ApprovalDecision, ApprovalStatus
from careerpilot.governance.domain.authorization import (
    AuthorizationFacts,
    Decision,
    DecisionKind,
    decide,
    effective_mode,
    validate_policy_change,
)
from careerpilot.governance.domain.gates import GateResult
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import ConflictError, NotFoundError
from careerpilot.shared.hashing import payload_sha256
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class GovernanceRepos:
    """Factories that build repositories bound to an open transaction."""

    policies: Callable[[Tx], PolicyRepository]
    approvals: Callable[[Tx], ApprovalRepository]
    audit: Callable[[Tx], AuditLog]


@dataclass(frozen=True, slots=True)
class AuthorizationOutcome:
    decision: Decision
    approval_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PolicyView:
    spec: ActionSpec
    mode: PolicyMode


Executor = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]
DecisionListener = Callable[[Approval], Awaitable[None]]


@dataclass(slots=True)
class GovernanceService:
    tx: TxFactory
    repos: GovernanceRepos
    integrations: IntegrationStatus
    caps: UsageCaps
    approval_ttl: timedelta = timedelta(hours=24)
    actions: Mapping[str, ActionSpec] = field(default_factory=lambda: ACTIONS)
    clock: Clock = utcnow
    # Called after a decision is committed (e.g. orchestration resumes the waiting run).
    decision_listeners: list[DecisionListener] = field(default_factory=list)

    # ----- authorization -----------------------------------------------------------------

    async def authorize(
        self,
        user_id: UUID,
        action: str,
        payload: dict[str, Any],
        *,
        actor: str,
        preview: dict[str, Any] | None = None,
        gate_results: Sequence[GateResult] = (),
        run_id: UUID | None = None,
    ) -> AuthorizationOutcome:
        """Single entry point for every external action. Creates an approval when needed."""
        spec = self.actions.get(action)
        integration_ok = True
        if spec is not None and spec.required_integration is not None:
            integration_ok = await self.integrations.is_connected(
                user_id, spec.required_integration
            )
        facts = AuthorizationFacts(
            integration_connected=integration_ok,
            caps_ok=await self.caps.within_caps(user_id, action),
            gates_passed=all(g.passed for g in gate_results),
        )
        async with self.tx(user_id) as tx:
            modes = await self.repos.policies(tx).get_modes()
            decision = decide(spec, modes.get(action), facts)
            approval_id: UUID | None = None
            if decision.kind is DecisionKind.REQUIRE_APPROVAL:
                now = self.clock()
                approval = Approval(
                    id=uuid7(),
                    user_id=user_id,
                    action=action,
                    payload=payload,
                    payload_sha256=payload_sha256(payload),
                    preview=preview or {},
                    status=ApprovalStatus.PENDING,
                    created_at=now,
                    expires_at=now + self.approval_ttl,
                    run_id=run_id,
                )
                await self.repos.approvals(tx).add(approval)
                approval_id = approval.id
            await self.repos.audit(tx).append(
                AuditEntry(
                    actor=actor,
                    action="authz.decision",
                    outcome=decision.kind.value,
                    user_id=user_id,
                    target_type="action",
                    target_id=action,
                    approval_request_id=approval_id,
                    data={"reason": decision.reason.value if decision.reason else None},
                )
            )
        return AuthorizationOutcome(decision, approval_id)

    # ----- approvals ---------------------------------------------------------------------

    async def list_approvals(
        self, user_id: UUID, status: ApprovalStatus | None, limit: int = 50
    ) -> list[Approval]:
        async with self.tx(user_id) as tx:
            items = await self.repos.approvals(tx).list(status, limit)
        if status is ApprovalStatus.PENDING:
            now = self.clock()
            items = [a for a in items if not a.is_expired(now)]
        return items

    async def get_approval(self, user_id: UUID, approval_id: UUID) -> Approval:
        async with self.tx(user_id) as tx:
            approval = await self.repos.approvals(tx).get(approval_id)
        if approval is None:
            raise NotFoundError("Approval request not found")
        return approval

    async def decide_approval(
        self,
        user_id: UUID,
        approval_id: UUID,
        decision: ApprovalDecision,
        echoed_sha256: str,
        note: str | None = None,
    ) -> Approval:
        async with self.tx(user_id) as tx:
            repo = self.repos.approvals(tx)
            approval = await repo.get(approval_id)
            if approval is None:
                raise NotFoundError("Approval request not found")
            now = self.clock()
            approval.ensure_decidable(now, echoed_sha256)
            new_status = (
                ApprovalStatus.APPROVED
                if decision is ApprovalDecision.APPROVE
                else ApprovalStatus.REJECTED
            )
            await repo.record_decision(approval_id, new_status, now, note)
            await self.repos.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action=f"approval.{new_status.value}",
                    outcome="success",
                    user_id=user_id,
                    target_type="action",
                    target_id=approval.action,
                    approval_request_id=approval_id,
                )
            )
            approval.status, approval.decided_at, approval.decision_note = new_status, now, note
        for listener in self.decision_listeners:
            try:
                await listener(approval)
            except Exception:
                # The decision stands; the listener's work is retried by its own recovery path.
                log.exception("approval_listener_failed", approval_id=str(approval_id))
        return approval

    async def execute_approved(
        self, user_id: UUID, approval_id: UUID, executor: Executor, *, actor: str
    ) -> dict[str, Any]:
        """Execute an approved action at most once, with the exact payload that was approved.

        The claim (APPROVED -> EXECUTING) commits before the external call. If the process dies
        mid-call the request stays EXECUTING and is never retried automatically (at-most-once).
        """
        async with self.tx(user_id) as tx:
            claimed = await self.repos.approvals(tx).claim_for_execution(approval_id, self.clock())
            if claimed is None:
                raise ConflictError(
                    "Not approved, expired or already used", code="APPROVAL_NOT_EXECUTABLE"
                )
            if not claimed.payload_intact():
                await self.repos.approvals(tx).finish_execution(
                    approval_id, ApprovalStatus.FAILED, self.clock(), {"error": "PAYLOAD_TAMPERED"}
                )
                await self._audit_execution(tx, user_id, claimed, actor, "tampered")
                tampered = True
            else:
                tampered = False
        if tampered:
            raise ConflictError(
                "Stored payload no longer matches its approval", code="PAYLOAD_TAMPERED"
            )

        try:
            result = await executor(claimed.payload)
        except Exception as exc:
            async with self.tx(user_id) as tx:
                await self.repos.approvals(tx).finish_execution(
                    approval_id, ApprovalStatus.FAILED, self.clock(), {"error": type(exc).__name__}
                )
                await self._audit_execution(tx, user_id, claimed, actor, "failure")
            raise
        async with self.tx(user_id) as tx:
            await self.repos.approvals(tx).finish_execution(
                approval_id, ApprovalStatus.EXECUTED, self.clock(), result
            )
            await self._audit_execution(tx, user_id, claimed, actor, "success")
        return result

    async def _audit_execution(
        self, tx: Tx, user_id: UUID, approval: Approval, actor: str, outcome: str
    ) -> None:
        await self.repos.audit(tx).append(
            AuditEntry(
                actor=actor,
                action="approval.execute",
                outcome=outcome,
                user_id=user_id,
                target_type="action",
                target_id=approval.action,
                approval_request_id=approval.id,
            )
        )

    # ----- permission policies -----------------------------------------------------------

    async def list_policies(self, user_id: UUID) -> list[PolicyView]:
        async with self.tx(user_id) as tx:
            modes = await self.repos.policies(tx).get_modes()
        return [
            PolicyView(spec, effective_mode(spec, modes.get(name)))
            for name, spec in self.actions.items()
        ]

    def check_policy_change(self, action: str, mode: PolicyMode) -> bool:
        """Validate a requested change; True when it needs a recent re-authentication."""
        validate_policy_change(self.actions.get(action), mode)
        return mode is PolicyMode.ALLOW

    async def set_policy(self, user_id: UUID, action: str, mode: PolicyMode) -> PolicyView:
        spec = validate_policy_change(self.actions.get(action), mode)
        async with self.tx(user_id) as tx:
            await self.repos.policies(tx).upsert(user_id, action, mode)
            await self.repos.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action="policy.updated",
                    outcome="success",
                    user_id=user_id,
                    target_type="action",
                    target_id=action,
                    data={"mode": mode.value},
                )
            )
        return PolicyView(spec, mode)

    # ----- audit -------------------------------------------------------------------------

    async def audit_trail(self, user_id: UUID, limit: int = 100) -> list[AuditRecord]:
        async with self.tx(user_id) as tx:
            return await self.repos.audit(tx).list_recent(limit)
