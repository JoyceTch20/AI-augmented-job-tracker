"""Ports implemented by governance.infrastructure (and, for integrations, by later modules)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from careerpilot.governance.domain.actions import PolicyMode
from careerpilot.governance.domain.approvals import Approval, ApprovalStatus
from careerpilot.shared.application.transactions import Tx


@dataclass(frozen=True, slots=True)
class AuditEntry:
    actor: str  # "user", "agent:<name>" or "system"
    action: str
    outcome: str  # "success", "failure", "denied", ...
    user_id: UUID | None = None
    target_type: str | None = None
    target_id: str | None = None
    approval_request_id: UUID | None = None
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AuditRecord:
    id: int
    created_at: datetime
    actor: str
    action: str
    outcome: str
    target_type: str | None
    target_id: str | None
    approval_request_id: UUID | None
    data: dict[str, Any]


class AuditLog(Protocol):
    async def append(self, entry: AuditEntry) -> int: ...
    async def list_recent(self, limit: int) -> list[AuditRecord]: ...


class PolicyRepository(Protocol):
    async def get_modes(self) -> dict[str, PolicyMode]: ...
    async def upsert(self, user_id: UUID, action: str, mode: PolicyMode) -> None: ...


class ApprovalRepository(Protocol):
    async def add(self, approval: Approval) -> None: ...
    async def get(self, approval_id: UUID) -> Approval | None: ...
    async def list(self, status: ApprovalStatus | None, limit: int) -> list[Approval]: ...
    async def record_decision(
        self, approval_id: UUID, status: ApprovalStatus, decided_at: datetime, note: str | None
    ) -> None: ...
    async def claim_for_execution(self, approval_id: UUID, now: datetime) -> Approval | None:
        """Atomically move APPROVED (and unexpired) -> EXECUTING. None if not claimable."""
        ...

    async def finish_execution(
        self, approval_id: UUID, status: ApprovalStatus, at: datetime, result: dict[str, Any]
    ) -> None: ...


class IntegrationStatus(Protocol):
    async def is_connected(self, user_id: UUID, provider: str) -> bool: ...


class UsageCaps(Protocol):
    async def within_caps(self, user_id: UUID, action: str) -> bool: ...


RepoFactory = Callable[[Tx], Any]
