from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.jobs.domain.postings import Decision, RemoteMode, SourceKind


class RunTrigger(StrEnum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"


class RunState(StrEnum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DiscoveryRunRecord:
    id: UUID
    user_id: UUID
    trigger: RunTrigger
    status: RunState
    created_at: datetime
    boards: int = 0
    fetched: int = 0
    new: int = 0
    updated: int = 0
    filtered_out: int = 0
    closed: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    finished_at: datetime | None = None


class PostingSort(StrEnum):
    RECENT = "recent"  # starred first, then newest
    SCORE = "score"  # best compatibility first; unscored last


@dataclass(frozen=True, slots=True)
class PostingQuery:
    decision: Decision | None = None
    starred: bool | None = None
    q: str | None = None
    source: SourceKind | None = None
    remote: RemoteMode | None = None
    include_closed: bool = False
    limit: int = 50
    offset: int = 0
    sort: PostingSort = PostingSort.RECENT
