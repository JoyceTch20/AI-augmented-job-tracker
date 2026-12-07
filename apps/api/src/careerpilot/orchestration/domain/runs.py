"""Workflow runs: a deterministic status machine shared by every workflow."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.shared.errors import ConflictError


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_USER = "waiting_user"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL = frozenset({RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED})

ALLOWED_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED}),
    RunStatus.RUNNING: frozenset(
        {RunStatus.WAITING_USER, RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.CANCELLED}
    ),
    RunStatus.WAITING_USER: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED, RunStatus.FAILED}),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}


def ensure_transition(current: RunStatus, target: RunStatus) -> None:
    if target not in ALLOWED_TRANSITIONS[current]:
        raise ConflictError(
            f"A run cannot go from {current.value} to {target.value}", code="INVALID_RUN_TRANSITION"
        )


class StepStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    WAITING = "waiting"
    FAILED = "failed"


@dataclass(slots=True)
class Run:
    id: UUID
    user_id: UUID
    workflow: str
    status: RunStatus
    input: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    output: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    waiting_for: dict[str, Any] | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Step:
    id: int
    run_id: UUID
    node: str
    status: StepStatus
    started_at: datetime
    finished_at: datetime | None = None
    error: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class EngineResult:
    """What a workflow engine reports after advancing a run."""

    outcome: str  # "interrupted" | "completed" | "failed"
    interrupt: dict[str, Any] | None = None
    output: dict[str, Any] | None = None
    error: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActivityEvent:
    id: int
    type: str
    payload: dict[str, Any]
    created_at: datetime
