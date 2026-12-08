"""Suggestions: how agents propose facts. Nothing machine-made reaches the knowledge base
until the user accepts it (possibly after editing it)."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.knowledge.domain.facts import MACHINE, FactKind, Origin, Provenance
from careerpilot.shared.errors import ConflictError, ValidationFailedError


class SuggestionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class Suggestion:
    id: UUID
    user_id: UUID
    kind: FactKind
    target_id: UUID | None  # None: a new fact; otherwise a change to an existing fact
    proposed: dict[str, Any]  # validated against the kind's schema when created
    reason: str
    origin: Origin  # how the agent got it (document_extracted / ai_inferred)
    created_by: str  # "agent:<name>"
    status: SuggestionStatus
    created_at: datetime
    decided_at: datetime | None = None
    fact_id: UUID | None = None  # the fact created or updated on acceptance
    # An achievement found under a new experience hangs off that experience's suggestion; its
    # `proposed` has no experience_id until the parent is accepted.
    parent_suggestion_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.origin.provenance not in MACHINE:
            raise ValidationFailedError("Suggestions carry a machine provenance")

    def decide(
        self, status: SuggestionStatus, now: datetime, fact_id: UUID | None = None
    ) -> "Suggestion":
        if self.status is not SuggestionStatus.PENDING:
            raise ConflictError("This suggestion was already decided", code="SUGGESTION_DECIDED")
        return replace(self, status=status, decided_at=now, fact_id=fact_id)


def accepted_origin(suggestion: Suggestion, now: datetime) -> Origin:
    """The accepted fact keeps its source (document, quote, confidence) and is now validated."""
    return replace(suggestion.origin, provenance=Provenance.USER_VALIDATED, validated_at=now)
