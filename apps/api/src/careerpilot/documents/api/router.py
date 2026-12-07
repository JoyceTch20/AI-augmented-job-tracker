"""Documents: upload (multipart), list, versions, download, extracted text, delete."""

from datetime import datetime
from typing import Annotated, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile, status
from pydantic import BaseModel

from careerpilot.documents.application.services import DocumentService, DocumentView
from careerpilot.documents.domain.documents import DocumentVersion, ScanStatus, TextStatus
from careerpilot.documents.domain.files import MAX_FILE_BYTES, DocumentKind
from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.shared.errors import ValidationFailedError

router = APIRouter(tags=["documents"])
CurrentUser = Annotated[Principal, Depends(current_principal)]


def _svc(request: Request) -> DocumentService:
    return cast(DocumentService, request.app.state.documents)


class VersionOut(BaseModel):
    id: UUID
    version_no: int
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    scan_status: ScanStatus
    scanned: bool  # False when no scanner ran (development without ClamAV)
    text_status: TextStatus
    text_chars: int | None
    text_error: str | None
    created_at: datetime


class DocumentOut(BaseModel):
    id: UUID
    kind: DocumentKind
    title: str
    created_at: datetime
    updated_at: datetime
    current: VersionOut | None
    versions: list[VersionOut]


class TextOut(BaseModel):
    text: str


def _version_out(v: DocumentVersion) -> VersionOut:
    return VersionOut(
        id=v.id,
        version_no=v.version_no,
        filename=v.filename,
        media_type=v.media_type.value,
        size_bytes=v.size_bytes,
        sha256=v.sha256,
        scan_status=v.scan_status,
        scanned=v.scan_engine not in (None, "none"),
        text_status=v.text_status,
        text_chars=v.text_chars,
        text_error=v.text_error,
        created_at=v.created_at,
    )


def document_out(view: DocumentView) -> DocumentOut:
    d, current = view.document, view.current
    return DocumentOut(
        id=d.id,
        kind=d.kind,
        title=d.title,
        created_at=d.created_at,
        updated_at=d.updated_at,
        current=_version_out(current) if current else None,
        versions=[_version_out(v) for v in view.versions],
    )


async def _read_bounded(file: UploadFile) -> bytes:
    """Read at most the size limit (+1 byte to detect overflow), never the whole body."""
    content = await file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ValidationFailedError("Files are limited to 10 MB", code="FILE_TOO_LARGE")
    return content


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def upload_document(
    request: Request,
    user: CurrentUser,
    file: Annotated[UploadFile, File()],
    kind: Annotated[DocumentKind, Form()],
    title: Annotated[str | None, Form(max_length=200)] = None,
) -> DocumentOut:
    view = await _svc(request).upload(
        user.user_id,
        kind=kind,
        content=await _read_bounded(file),
        filename=file.filename,
        title=title,
    )
    return document_out(view)


@router.post("/documents/{document_id}/versions", status_code=status.HTTP_201_CREATED)
async def upload_version(
    document_id: UUID,
    request: Request,
    user: CurrentUser,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    view = await _svc(request).upload(
        user.user_id,
        kind=DocumentKind.OTHER,  # ignored: a new version keeps the document's kind
        content=await _read_bounded(file),
        filename=file.filename,
        document_id=document_id,
    )
    return document_out(view)


@router.get("/documents")
async def list_documents(request: Request, user: CurrentUser) -> list[DocumentOut]:
    return [document_out(v) for v in await _svc(request).list_documents(user.user_id)]


@router.get("/documents/{document_id}")
async def get_document(document_id: UUID, request: Request, user: CurrentUser) -> DocumentOut:
    return document_out(await _svc(request).get(user.user_id, document_id))


@router.get(
    "/documents/{document_id}/versions/{version_id}/content",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}}},
)
async def download_version(
    document_id: UUID, version_id: UUID, request: Request, user: CurrentUser
) -> Response:
    """Always a download (never rendered by the browser), and only once scanned clean."""
    file = await _svc(request).content(user.user_id, document_id, version_id)
    ascii_name = file.filename.encode("ascii", "replace").decode().replace("?", "_")
    return Response(
        content=file.content,
        media_type=file.media_type.value,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(file.filename)}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "sandbox; default-src 'none'",
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/documents/{document_id}/versions/{version_id}/text")
async def version_text(
    document_id: UUID, version_id: UUID, request: Request, user: CurrentUser
) -> TextOut:
    return TextOut(text=await _svc(request).text(user.user_id, document_id, version_id))


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: UUID, request: Request, user: CurrentUser) -> None:
    await _svc(request).delete(user.user_id, document_id)
