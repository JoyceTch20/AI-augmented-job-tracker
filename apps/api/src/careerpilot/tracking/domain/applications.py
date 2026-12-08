"""Applications and their status state machine (ADR-0015).

`TRANSITIONS` is the single source of truth for which moves are allowed and who may make them.
Anything else needs `force` with a written reason, and is recorded as forced.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.shared.errors import ConflictError, ValidationFailedError


class Status(StrEnum):
    QUALIFIED = "qualified"
    DOCUMENTS_GENERATED = "documents_generated"
    AWAITING_USER_VALIDATION = "awaiting_user_validation"
    READY_TO_APPLY = "ready_to_apply"
    MANUAL_ACTION_REQUIRED = "manual_action_required"
    SUBMITTED = "submitted"
    INTERVIEW = "interview"
    OFFER_RECEIVED = "offer_received"
    REJECTED = "rejected"
    CLOSED = "closed"


class Actor(StrEnum):
    USER = "user"
    BUILDER = "agent:builder"


class CloseReason(StrEnum):
    ACCEPTED_OFFER = "accepted_offer"
    DECLINED_OFFER = "declined_offer"
    WITHDREW = "withdrew"
    NO_RESPONSE = "no_response"
    NOT_APPLYING = "not_applying"
    OTHER = "other"


S, U, B = Status, frozenset({Actor.USER}), frozenset({Actor.BUILDER})

# from -> {to: actors allowed to make that move without forcing}
TRANSITIONS: dict[Status, dict[Status, frozenset[Actor]]] = {
    S.QUALIFIED: {S.DOCUMENTS_GENERATED: B, S.SUBMITTED: U, S.CLOSED: U},
    S.DOCUMENTS_GENERATED: {S.AWAITING_USER_VALIDATION: B, S.QUALIFIED: B, S.CLOSED: U},
    S.AWAITING_USER_VALIDATION: {
        S.DOCUMENTS_GENERATED: B,  # changes requested: a new version is being made
        S.READY_TO_APPLY: B,
        S.QUALIFIED: B,  # draft discarded
        S.SUBMITTED: U,  # applied without waiting for the approval
        S.CLOSED: U,
    },
    S.READY_TO_APPLY: {
        S.SUBMITTED: U,
        S.MANUAL_ACTION_REQUIRED: B,
        S.AWAITING_USER_VALIDATION: B,  # draft reopened
        S.QUALIFIED: B,  # draft discarded
        S.CLOSED: U,
    },
    S.MANUAL_ACTION_REQUIRED: {S.SUBMITTED: U, S.CLOSED: U},
    S.SUBMITTED: {S.INTERVIEW: U, S.OFFER_RECEIVED: U, S.REJECTED: U, S.CLOSED: U},
    S.INTERVIEW: {S.OFFER_RECEIVED: U, S.REJECTED: U, S.CLOSED: U},
    S.OFFER_RECEIVED: {S.CLOSED: U},
    S.REJECTED: {S.CLOSED: U},
    S.CLOSED: {},
}

OPEN_STATUSES = frozenset(s for s in Status if s is not S.CLOSED)
# Statuses the builder may still change; from submitted on, the status is the user's.
PRE_SUBMISSION = frozenset(
    {S.QUALIFIED, S.DOCUMENTS_GENERATED, S.AWAITING_USER_VALIDATION, S.READY_TO_APPLY}
)
# Reached only by marking the application as submitted (records the date and documents used).
SUBMIT_ONLY = frozenset({S.SUBMITTED})
RESPONDED = frozenset({S.INTERVIEW, S.OFFER_RECEIVED, S.REJECTED})


def allowed(src: Status, dst: Status, actor: Actor) -> bool:
    return actor in TRANSITIONS[src].get(dst, frozenset())


def user_moves(src: Status) -> list[Status]:
    """Moves the user can make from `src` with the status endpoint (no force needed)."""
    return [
        dst
        for dst, actors in TRANSITIONS[src].items()
        if Actor.USER in actors and dst not in SUBMIT_ONLY
    ]


class ApplyMethod(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    EMAIL = "email"
    EXTERNAL_FORM = "external_form"
    UNKNOWN = "unknown"


class DocumentsUsed(StrEnum):
    APPROVED_DRAFT = "approved_draft"
    OWN = "own"  # the user's own documents, not made here


@dataclass(slots=True)
class Application:
    id: UUID
    user_id: UUID
    posting_id: UUID
    status: Status
    created_at: datetime
    updated_at: datetime
    status_changed_at: datetime
    close_reason: CloseReason | None = None
    submitted_at: datetime | None = None
    documents_used: DocumentsUsed | None = None
    submitted_draft_id: UUID | None = None
    evidence_document_id: UUID | None = None
    submission_note: str | None = None


@dataclass(frozen=True, slots=True)
class Event:
    id: UUID
    user_id: UUID
    application_id: UUID
    from_status: Status | None  # None: the application was created
    to_status: Status
    actor: Actor
    forced: bool
    reason: str | None
    created_at: datetime


class InterviewKind(StrEnum):
    PHONE = "phone"
    VIDEO = "video"
    ONSITE = "onsite"
    TECHNICAL = "technical"
    HR = "hr"
    OTHER = "other"


class InterviewOutcome(StrEnum):
    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class Interview:
    id: UUID
    user_id: UUID
    application_id: UUID
    scheduled_at: datetime
    kind: InterviewKind
    outcome: InterviewOutcome
    created_at: datetime
    updated_at: datetime
    duration_minutes: int | None = None
    location: str | None = None
    interviewers: list[dict[str, Any]] = field(default_factory=list)  # [{name, role}]
    notes: str | None = None


@dataclass(slots=True)
class Note:
    id: UUID
    user_id: UUID
    application_id: UUID
    body: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class Move:
    """A validated status change, ready to be applied and recorded."""

    src: Status
    dst: Status
    actor: Actor
    forced: bool
    reason: str | None


def plan_move(
    app: Application,
    dst: Status,
    actor: Actor,
    *,
    reason: str | None = None,
    force: bool = False,
    close_reason: CloseReason | None = None,
) -> Move:
    """Check a move against the table. Raises when it is not allowed."""
    src = app.status
    reason = reason.strip() if reason else None
    if src is dst:
        raise ConflictError(f"The application is already {dst.value}", code="SAME_STATUS")
    if dst is S.CLOSED and close_reason is None:
        raise ValidationFailedError(
            "Say why the application is closed",
            code="CLOSE_REASON_REQUIRED",
            errors=[{"loc": ["body", "close_reason"], "msg": "required", "type": "missing"}],
        )
    if dst is not S.CLOSED and close_reason is not None:
        raise ValidationFailedError(
            "A close reason only goes with the closed status", code="CLOSE_REASON_UNEXPECTED"
        )
    if allowed(src, dst, actor):
        return Move(src, dst, actor, False, reason)
    if not force:
        raise ConflictError(
            f"An application cannot move from {src.value} to {dst.value}",
            code="TRANSITION_NOT_ALLOWED",
        )
    if actor is not Actor.USER:
        raise ConflictError("Only you can force a status change", code="TRANSITION_NOT_ALLOWED")
    if not reason or len(reason) < 3:
        raise ValidationFailedError(
            "Give a reason to force a status change",
            code="REASON_REQUIRED",
            errors=[{"loc": ["body", "reason"], "msg": "required to force", "type": "missing"}],
        )
    return Move(src, dst, actor, True, reason)


def apply_move(
    app: Application, move: Move, now: datetime, close_reason: CloseReason | None
) -> None:
    app.status = move.dst
    app.status_changed_at = app.updated_at = now
    app.close_reason = close_reason if move.dst is S.CLOSED else None


# The draft lifecycle as tracking sees it (builder statuses, as strings: no builder import).
DRAFT_TARGETS: dict[str, Status] = {
    "building": S.DOCUMENTS_GENERATED,
    "review": S.AWAITING_USER_VALIDATION,
    "approved": S.READY_TO_APPLY,
    "discarded": S.QUALIFIED,
    "failed": S.QUALIFIED,
}


def draft_path(current: Status, draft_status: str) -> list[Status]:
    """The builder moves that bring `current` in line with the draft (empty: nothing to do).

    Never touches an application the user already submitted or closed."""
    target = DRAFT_TARGETS.get(draft_status)
    if target is None or current not in PRE_SUBMISSION or current is target:
        return []
    if draft_status == "building":
        # A new build starts from qualified; an edit or reopen keeps the review status.
        return [S.DOCUMENTS_GENERATED] if current is S.QUALIFIED else []
    if draft_status == "failed":
        return [S.QUALIFIED] if current is S.DOCUMENTS_GENERATED else []
    path: list[Status] = []
    node = current
    # Walk forward through the documents stages, using only builder moves.
    for _ in range(4):
        if allowed(node, target, Actor.BUILDER):
            path.append(target)
            return path
        step = {
            S.QUALIFIED: S.DOCUMENTS_GENERATED,
            S.DOCUMENTS_GENERATED: S.AWAITING_USER_VALIDATION,
        }.get(node)
        if step is None or not allowed(node, step, Actor.BUILDER):
            return []
        path.append(step)
        node = step
    return []
