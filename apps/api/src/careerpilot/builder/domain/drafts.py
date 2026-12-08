"""Application drafts: a CV and a letter for one job, versioned, reviewed, then approved."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.shared.errors import ConflictError


class DraftStatus(StrEnum):
    BUILDING = "building"  # the first versions are being written and compiled
    REVIEW = "review"  # waiting for the user to check, edit and approve
    APPROVED = "approved"  # the user approved these exact versions
    FAILED = "failed"  # the build failed; the user can try again
    DISCARDED = "discarded"


class DocKind(StrEnum):
    CV = "cv"
    LETTER = "letter"


class RenderStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


@dataclass(slots=True)
class Draft:
    id: UUID
    user_id: UUID
    posting_id: UUID
    language: str
    template: str
    max_pages: int
    status: DraftStatus
    created_at: datetime
    updated_at: datetime
    run_id: UUID | None = None
    error: str | None = None
    approved_cv_version_id: UUID | None = None
    approved_letter_version_id: UUID | None = None
    approved_at: datetime | None = None


@dataclass(slots=True)
class DraftVersion:
    id: UUID
    user_id: UUID
    draft_id: UUID
    kind: DocKind
    number: int
    content: dict[str, Any]
    content_sha256: str
    validation: dict[str, Any]
    created_at: datetime
    edited: bool = False  # True when the user changed something in this version
    render_status: RenderStatus = RenderStatus.PENDING
    pdf_key: str | None = None
    pdf_sha256: str | None = None
    pdf_pages: int | None = None
    pdf_checks: list[dict[str, str]] = field(default_factory=list)
    render_error: str | None = None
    rendered_at: datetime | None = None

    @property
    def errors(self) -> int:
        return int(self.validation.get("errors", 0)) + sum(
            1 for i in self.pdf_checks if i.get("severity") == "error"
        )

    @property
    def warnings(self) -> int:
        return int(self.validation.get("warnings", 0)) + sum(
            1 for i in self.pdf_checks if i.get("severity") == "warning"
        )


def ensure_approvable(
    version: DraftVersion | None, echoed_sha256: str, acknowledged_warnings: bool
) -> DraftVersion:
    """The approval gate for one document: the exact version shown, rendered, without errors."""
    if version is None:
        raise ConflictError("There is nothing to approve yet", code="NOTHING_TO_APPROVE")
    if version.content_sha256 != echoed_sha256:
        raise ConflictError(
            "This document changed since you looked at it. Review it again.", code="VERSION_CHANGED"
        )
    if version.render_status is not RenderStatus.READY:
        raise ConflictError("The PDF is not ready yet", code="NOT_RENDERED")
    if version.errors:
        raise ConflictError("Fix the problems marked as errors before approving", code="HAS_ERRORS")
    if version.warnings and not acknowledged_warnings:
        raise ConflictError(
            "Confirm that you have read the warnings", code="WARNINGS_NOT_ACKNOWLEDGED"
        )
    return version
