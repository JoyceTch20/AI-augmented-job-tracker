from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from careerpilot.documents.domain.documents import (
    Document,
    DocumentVersion,
    ScanResult,
    TextStatus,
)
from careerpilot.documents.domain.files import MediaType


class ObjectStorage(Protocol):
    async def put(self, key: str, content: bytes) -> None: ...
    async def get(self, key: str) -> bytes: ...
    async def delete(self, key: str) -> None:
        """Missing keys are not an error."""
        ...


class ScannerUnavailableError(Exception):
    """The scanner could not be reached: worth retrying later, unlike a FAILED verdict."""


class MalwareScanner(Protocol):
    async def scan(self, content: bytes) -> ScanResult:
        """CLEAN, INFECTED, or FAILED when the scanner cannot decide this file.

        Raises ScannerUnavailableError when it cannot be reached at all.
        """
        ...


class TextExtractor(Protocol):
    async def extract(self, media_type: MediaType, content: bytes) -> str:
        """Plain text; raises TextExtractionError with a user-facing reason code."""
        ...


class TextExtractionError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # e.g. "no_text", "encrypted", "timeout", "unreadable"


class DocumentRepository(Protocol):
    """Tenant-scoped (RLS)."""

    async def add_document(self, document: Document) -> None: ...
    async def get_document(self, document_id: UUID) -> Document | None: ...
    async def list_documents(self) -> list[Document]: ...
    async def set_current_version(
        self, document_id: UUID, version_id: UUID, at: datetime
    ) -> None: ...
    async def delete_document(self, document_id: UUID) -> None: ...
    async def add_version(self, version: DocumentVersion) -> None: ...
    async def get_version(self, version_id: UUID) -> DocumentVersion | None: ...
    async def versions(self, document_id: UUID) -> list[DocumentVersion]: ...
    async def next_version_no(self, document_id: UUID) -> int: ...
    async def used_bytes(self) -> int: ...
    async def record_scan(
        self, version_id: UUID, result: ScanResult, at: datetime, text_status: TextStatus
    ) -> bool:
        """Only from PENDING; False if already scanned (duplicate job)."""
        ...

    async def record_text(
        self,
        version_id: UUID,
        status: TextStatus,
        *,
        text_key: str | None = None,
        chars: int | None = None,
        error: str | None = None,
    ) -> bool:
        """Only from PENDING; False otherwise."""
        ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...


class JobQueue(Protocol):
    async def enqueue(self, task: str, **kwargs: str) -> None: ...
