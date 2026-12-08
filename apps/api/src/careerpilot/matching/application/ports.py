"""What the matching use cases need from the outside world."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class MatchRecord:
    posting_id: UUID
    score: int | None
    confidence: float
    preset: str
    result: dict[str, Any]  # MatchResult.to_json() plus the requirements read
    profile_hash: str  # what the user's side looked like (facts, profile, preferences, preset)
    posting_hash: str  # what the posting looked like
    updated_at: datetime


class MatchRepository(Protocol):
    async def get(self, posting_id: UUID) -> MatchRecord | None: ...
    async def hashes(self) -> dict[UUID, tuple[str, str]]:
        """posting id -> (profile hash, posting hash) of every stored result."""
        ...

    async def save(self, records: list[MatchRecord]) -> None:
        """Insert or replace (one result per posting)."""
        ...

    async def get_preset(self) -> str | None: ...
    async def set_preset(self, preset: str, now: datetime) -> None: ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...


class MatchQueue(Protocol):
    async def request_refresh(self, user_id: UUID) -> bool:
        """Queue a background refresh; False if one is already waiting."""
        ...
