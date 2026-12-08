"""Documents and their versions, and when their content may be used."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from careerpilot.documents.domain.files import DocumentKind, MediaType
from careerpilot.shared.errors import ConflictError


class ScanStatus(StrEnum):
    PENDING = "pending"
    CLEAN = "clean"
    INFECTED = "infected"
    FAILED = "failed"  # the scanner could not decide; the file stays unusable


class TextStatus(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class DocumentVersion:
    id: UUID
    document_id: UUID
    user_id: UUID
    version_no: int
    storage_key: str
    filename: str
    media_type: MediaType
    size_bytes: int
    sha256: str
    scan_status: ScanStatus
    text_status: TextStatus
    created_by: str
    created_at: datetime
    scan_engine: str | None = None  # "clamav", or "none" in development without a scanner
    scan_signature: str | None = None
    scanned_at: datetime | None = None
    text_key: str | None = None
    text_chars: int | None = None
    text_error: str | None = None

    def ensure_usable(self) -> None:
        """Content can be read, downloaded or parsed only once scanned clean."""
        if self.scan_status is ScanStatus.CLEAN:
            return
        if self.scan_status is ScanStatus.PENDING:
            raise ConflictError("This file is still being checked", code="DOCUMENT_NOT_READY")
        raise ConflictError("This file failed the security check", code="DOCUMENT_BLOCKED")


@dataclass(frozen=True, slots=True)
class Document:
    id: UUID
    user_id: UUID
    kind: DocumentKind
    title: str
    created_at: datetime
    updated_at: datetime
    current_version_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ScanResult:
    status: ScanStatus  # CLEAN, INFECTED or FAILED
    engine: str
    signature: str | None = None


def storage_key(user_id: UUID, document_id: UUID, version_id: UUID, part: str = "content") -> str:
    """Keys carry ids only: no user-supplied names reach the storage layer."""
    return f"users/{user_id}/documents/{document_id}/{version_id}/{part}"
