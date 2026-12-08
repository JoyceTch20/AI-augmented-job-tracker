from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from careerpilot.extraction.domain.model import (
    Candidate,
    ExtractionRun,
    FailureReason,
    LlmCall,
    LlmUsage,
)


class ExtractorError(Exception):
    """The model call did not give usable output. `usage` is set when tokens were billed."""

    def __init__(self, reason: FailureReason, usage: LlmUsage | None = None) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.usage = usage


class ExtractionResult(Protocol):
    @property
    def candidates(self) -> list[Candidate]: ...
    @property
    def usage(self) -> LlmUsage: ...


class FactExtractor(Protocol):
    """Reads a CV's text and returns candidate facts, each with its supporting quote."""

    @property
    def model(self) -> str: ...
    @property
    def max_output_tokens(self) -> int: ...

    async def extract(self, cv_text: str) -> ExtractionResult: ...


class ExtractionRepository(Protocol):
    async def consent(self, user_id: UUID) -> tuple[datetime, str] | None: ...
    async def grant_consent(self, user_id: UUID, at: datetime, notice_version: str) -> None: ...
    async def withdraw_consent(self, user_id: UUID) -> bool: ...

    async def spent_since(self, user_id: UUID, since: datetime) -> int:
        """Micro-dollars billed to the user since `since`."""
        ...

    async def add_call(self, call: LlmCall) -> None: ...

    async def add_run(self, run: ExtractionRun) -> bool:
        """False when a run for that version is already in flight."""
        ...

    async def get_run(self, run_id: UUID) -> ExtractionRun | None: ...
    async def active_run(self, version_id: UUID) -> ExtractionRun | None: ...
    async def save_run(self, run: ExtractionRun) -> None: ...
    async def list_runs(self, document_id: UUID | None, limit: int) -> list[ExtractionRun]: ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...


class JobQueue(Protocol):
    async def enqueue(self, task: str, **kwargs: str) -> None: ...
