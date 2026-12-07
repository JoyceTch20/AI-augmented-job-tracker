"""What files we accept, decided from their content (never from the name or the browser's word).

Pure functions: the upload path and the tests call them directly.
"""

import io
import re
import unicodedata
import zipfile
from enum import StrEnum

from careerpilot.shared.errors import ValidationFailedError

MAX_FILE_BYTES = 10 * 1024 * 1024
USER_QUOTA_BYTES = 200 * 1024 * 1024

# DOCX files are ZIP archives: bound what decompressing them may cost (zip bombs).
DOCX_MAX_ENTRIES = 1000
DOCX_MAX_UNCOMPRESSED = 50 * 1024 * 1024
DOCX_MAX_RATIO = 100


class MediaType(StrEnum):
    PDF = "application/pdf"
    DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    TEX = "application/x-tex"
    PNG = "image/png"
    JPEG = "image/jpeg"


EXTENSIONS = {
    MediaType.PDF: "pdf",
    MediaType.DOCX: "docx",
    MediaType.TEX: "tex",
    MediaType.PNG: "png",
    MediaType.JPEG: "jpg",
}
TEXT_EXTRACTABLE = frozenset({MediaType.PDF, MediaType.DOCX, MediaType.TEX})


class DocumentKind(StrEnum):
    CV = "cv"
    CERTIFICATE = "certificate"
    EVIDENCE = "evidence"  # proof of a project or achievement
    OTHER = "other"


ALLOWED: dict[DocumentKind, frozenset[MediaType]] = {
    DocumentKind.CV: frozenset({MediaType.PDF, MediaType.DOCX, MediaType.TEX}),
    DocumentKind.CERTIFICATE: frozenset({MediaType.PDF, MediaType.PNG, MediaType.JPEG}),
    DocumentKind.EVIDENCE: frozenset(
        {MediaType.PDF, MediaType.DOCX, MediaType.PNG, MediaType.JPEG}
    ),
    DocumentKind.OTHER: frozenset({MediaType.PDF, MediaType.DOCX, MediaType.PNG, MediaType.JPEG}),
}

_TEX_MARKERS = (b"\\documentclass", b"\\begin{", b"\\section")


def _is_docx(content: bytes) -> bool:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError):
        return False
    return "[Content_Types].xml" in names and "word/document.xml" in names


def sniff(content: bytes) -> MediaType | None:
    """The file's real type from its first bytes (and structure, for DOCX)."""
    if content.startswith(b"%PDF-"):
        return MediaType.PDF
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return MediaType.PNG
    if content.startswith(b"\xff\xd8\xff"):
        return MediaType.JPEG
    if content.startswith(b"PK\x03\x04"):
        return MediaType.DOCX if _is_docx(content) else None
    if b"\x00" not in content and any(m in content[:65536] for m in _TEX_MARKERS):
        try:
            content.decode("utf-8")
        except UnicodeDecodeError:
            return None
        return MediaType.TEX
    return None


def check_docx_archive(content: bytes) -> None:
    """Refuse archives that would be expensive or dangerous to open."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, ValueError) as exc:
        raise ValidationFailedError("This Word file is damaged", code="FILE_INVALID") from exc
    if len(entries) > DOCX_MAX_ENTRIES:
        raise ValidationFailedError("This Word file has too many parts", code="FILE_INVALID")
    total = 0
    for entry in entries:
        name = entry.filename
        if name.startswith(("/", "\\")) or ".." in name.split("/"):
            raise ValidationFailedError("This Word file is malformed", code="FILE_INVALID")
        total += entry.file_size
        if entry.compress_size and entry.file_size / entry.compress_size > DOCX_MAX_RATIO:
            raise ValidationFailedError("This Word file is malformed", code="FILE_INVALID")
    if total > DOCX_MAX_UNCOMPRESSED:
        raise ValidationFailedError("This Word file is too large once opened", code="FILE_INVALID")


def accept_file(kind: DocumentKind, content: bytes) -> MediaType:
    """Validate an upload for a document kind; returns its sniffed type."""
    if not content:
        raise ValidationFailedError("The file is empty", code="FILE_EMPTY")
    if len(content) > MAX_FILE_BYTES:
        raise ValidationFailedError("Files are limited to 10 MB", code="FILE_TOO_LARGE")
    media_type = sniff(content)
    if media_type is None or media_type not in ALLOWED[kind]:
        allowed = ", ".join(sorted(EXTENSIONS[m].upper() for m in ALLOWED[kind]))
        raise ValidationFailedError(
            f"This file type is not accepted here. Accepted: {allowed}", code="FILE_TYPE_REFUSED"
        )
    if media_type is MediaType.DOCX:
        check_docx_archive(content)
    return media_type


_UNSAFE = re.compile(r"[^\w .()\-]+", re.UNICODE)


def display_filename(raw: str | None, media_type: MediaType) -> str:
    """A safe name for display and downloads: no path, no control or quote characters."""
    name = unicodedata.normalize("NFC", (raw or "").replace("\\", "/").rsplit("/", 1)[-1])
    stem = _UNSAFE.sub("_", name.rsplit(".", 1)[0] if "." in name else name).strip(" ._")[:120]
    return f"{stem or 'document'}.{EXTENSIONS[media_type]}"
