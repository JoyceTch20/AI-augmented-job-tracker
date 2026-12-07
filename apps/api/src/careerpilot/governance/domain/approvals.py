"""Approval requests: an exact payload, bound by hash, approved once, executed at most once."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.shared.errors import ConflictError
from careerpilot.shared.hashing import payload_sha256


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"


class ApprovalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"


@dataclass(slots=True)
class Approval:
    id: UUID
    user_id: UUID
    action: str
    payload: dict[str, Any]
    payload_sha256: str
    preview: dict[str, Any]
    status: ApprovalStatus
    created_at: datetime
    expires_at: datetime
    run_id: UUID | None = None
    decided_at: datetime | None = None
    executed_at: datetime | None = None
    decision_note: str | None = None
    result: dict[str, Any] | None = None

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def display_status(self, now: datetime) -> str:
        """Pending approvals past their expiry are shown (and treated) as expired."""
        if self.status is ApprovalStatus.PENDING and self.is_expired(now):
            return "expired"
        return self.status.value

    def payload_intact(self) -> bool:
        return payload_sha256(self.payload) == self.payload_sha256

    def ensure_decidable(self, now: datetime, echoed_sha256: str) -> None:
        if self.status is not ApprovalStatus.PENDING:
            raise ConflictError("This request was already decided", code="APPROVAL_NOT_PENDING")
        if self.is_expired(now):
            raise ConflictError("This request has expired", code="APPROVAL_EXPIRED")
        if echoed_sha256 != self.payload_sha256:
            # The user approved something other than what is stored: refuse.
            raise ConflictError(
                "The content changed since it was displayed", code="PAYLOAD_HASH_MISMATCH"
            )
