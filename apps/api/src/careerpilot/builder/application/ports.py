from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from careerpilot.builder.domain.drafts import DocKind, Draft, DraftVersion
from careerpilot.builder.domain.selection import Posting


@dataclass(frozen=True, slots=True)
class CompileResult:
    pdf: bytes
    log: str


class CompileError(Exception):
    def __init__(self, code: str, message: str, log: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.log = log


class DocumentCompiler(Protocol):
    async def compile(self, tex: str) -> CompileResult: ...


@dataclass(frozen=True, slots=True)
class PdfText:
    pages: int
    text: str


class PdfReader(Protocol):
    def read(self, pdf: bytes) -> PdfText: ...


class Renderer(Protocol):
    def cv(self, content: Any) -> str: ...
    def letter(self, content: Any) -> str: ...


class ObjectStorage(Protocol):
    async def put(self, key: str, content: bytes) -> None: ...
    async def get(self, key: str) -> bytes: ...


class DraftRepository(Protocol):
    async def add(self, draft: Draft) -> None: ...
    async def get(self, draft_id: UUID, *, lock: bool = False) -> Draft | None: ...
    async def active_for(self, posting_id: UUID) -> Draft | None: ...
    async def list_drafts(self, limit: int) -> list[Draft]: ...
    async def save(self, draft: Draft) -> None: ...
    async def add_version(self, version: DraftVersion) -> None: ...
    async def get_version(self, version_id: UUID) -> DraftVersion | None: ...
    async def latest(self, draft_id: UUID, kind: DocKind) -> DraftVersion | None: ...
    async def versions(self, draft_id: UUID, kind: DocKind | None) -> list[DraftVersion]: ...
    async def next_number(self, draft_id: UUID, kind: DocKind) -> int: ...
    async def save_version(self, version: DraftVersion) -> None: ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...


class RenderQueue(Protocol):
    async def render(self, user_id: UUID, version_id: UUID) -> None: ...


class Workflows(Protocol):
    """The orchestration side, seen from the builder (wired in the composition root)."""

    async def start(self, user_id: UUID, draft_id: UUID) -> UUID: ...
    async def resume(self, user_id: UUID, run_id: UUID, decision: str) -> bool: ...


class PostingSource(Protocol):
    """The user's job, as the builder needs it (jobs, wired in the composition root)."""

    async def posting(self, user_id: UUID, posting_id: UUID) -> Posting: ...
