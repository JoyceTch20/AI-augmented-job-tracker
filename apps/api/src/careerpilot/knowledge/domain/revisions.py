"""Edit history: an append-only record of every change to the user's knowledge."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID


class Entity(StrEnum):
    FACT = "fact"
    PROFILE = "profile"
    PREFERENCES = "preferences"


class Operation(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    VALIDATE = "validate"
    DELETE = "delete"


@dataclass(frozen=True, slots=True)
class Revision:
    entity: Entity
    entity_id: UUID  # fact id, or the user id for profile/preferences
    op: Operation
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    actor: str  # "user" or "agent:<name>"
    reason: str | None = None
    id: int | None = None
    created_at: datetime | None = None
