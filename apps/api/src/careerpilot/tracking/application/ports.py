"""What tracking needs from the rest of the system, wired in the composition root."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from careerpilot.tracking.domain.applications import (
    Application,
    Event,
    Interview,
    Note,
    Status,
)


class TrackingRepository(Protocol):
    async def add(self, app: Application) -> None: ...
    async def get(self, app_id: UUID, *, lock: bool = False) -> Application | None: ...
    async def for_posting(self, posting_id: UUID, *, lock: bool = False) -> Application | None: ...
    async def list_apps(
        self, statuses: frozenset[Status] | None, limit: int
    ) -> list[Application]: ...
    async def save(self, app: Application) -> None: ...
    async def add_event(self, event: Event) -> None: ...
    async def events(self, app_id: UUID | None) -> list[Event]: ...
    async def add_interview(self, interview: Interview) -> None: ...
    async def get_interview(self, interview_id: UUID) -> Interview | None: ...
    async def save_interview(self, interview: Interview) -> None: ...
    async def delete_interview(self, interview_id: UUID) -> bool: ...
    async def interviews(
        self, app_id: UUID | None, after: datetime | None = None, limit: int = 200
    ) -> list[Interview]: ...
    async def add_note(self, note: Note) -> None: ...
    async def get_note(self, note_id: UUID) -> Note | None: ...
    async def save_note(self, note: Note) -> None: ...
    async def delete_note(self, note_id: UUID) -> bool: ...
    async def notes(self, app_id: UUID) -> list[Note]: ...


@dataclass(frozen=True, slots=True)
class JobInfo:
    id: UUID
    title: str
    company: str
    location: str | None
    apply_url: str | None
    sources: tuple[str, ...]  # where it was found: greenhouse, lever, ashby, url, paste
    open: bool


class Jobs(Protocol):
    async def job(self, user_id: UUID, posting_id: UUID) -> JobInfo: ...  # 404 if not yours


@dataclass(frozen=True, slots=True)
class DocInfo:
    version_id: UUID
    number: int
    pdf_ready: bool
    pdf_sha256: str | None


@dataclass(frozen=True, slots=True)
class DraftInfo:
    id: UUID
    status: str  # the builder's status: building, review, approved, failed
    language: str
    template: str
    approved_at: datetime | None
    cv: DocInfo | None  # the approved version when approved, else the latest
    letter: DocInfo | None


class Drafts(Protocol):
    async def for_posting(self, user_id: UUID, posting_id: UUID) -> DraftInfo | None: ...


@dataclass(frozen=True, slots=True)
class ApplicantInfo:
    profile: dict[str, Any]
    preferences: dict[str, Any]
    languages: list[str] = field(default_factory=list)  # "French (native)", "English (C1)"


class Applicant(Protocol):
    async def info(self, user_id: UUID) -> ApplicantInfo: ...


class EvidenceFiles(Protocol):
    async def check(self, user_id: UUID, document_id: UUID) -> None:
        """Raise unless the document is yours and is a proof (kind `evidence`)."""
        ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...
