from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.documents.domain.documents import (
    Document,
    DocumentVersion,
    ScanResult,
    ScanStatus,
    TextStatus,
)
from careerpilot.documents.domain.files import DocumentKind, MediaType
from careerpilot.documents.infrastructure.models import DocumentRow, DocumentVersionRow


def _document(r: DocumentRow) -> Document:
    return Document(
        id=r.id,
        user_id=r.user_id,
        kind=DocumentKind(r.kind),
        title=r.title,
        created_at=r.created_at,
        updated_at=r.updated_at,
        current_version_id=r.current_version_id,
    )


def _version(r: DocumentVersionRow) -> DocumentVersion:
    return DocumentVersion(
        id=r.id,
        document_id=r.document_id,
        user_id=r.user_id,
        version_no=r.version_no,
        storage_key=r.storage_key,
        filename=r.filename,
        media_type=MediaType(r.media_type),
        size_bytes=r.size_bytes,
        sha256=r.sha256,
        scan_status=ScanStatus(r.scan_status),
        text_status=TextStatus(r.text_status),
        created_by=r.created_by,
        created_at=r.created_at,
        scan_engine=r.scan_engine,
        scan_signature=r.scan_signature,
        scanned_at=r.scanned_at,
        text_key=r.text_key,
        text_chars=r.text_chars,
        text_error=r.text_error,
    )


class SqlDocumentRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add_document(self, d: Document) -> None:
        await self._s.execute(
            insert(DocumentRow).values(
                id=d.id,
                user_id=d.user_id,
                kind=d.kind.value,
                title=d.title,
                current_version_id=d.current_version_id,
                created_at=d.created_at,
                updated_at=d.updated_at,
            )
        )

    async def get_document(self, document_id: UUID) -> Document | None:
        row = await self._s.scalar(
            select(DocumentRow)
            .where(DocumentRow.id == document_id)
            .execution_options(populate_existing=True)
        )
        return _document(row) if row else None

    async def list_documents(self) -> list[Document]:
        rows = await self._s.scalars(
            select(DocumentRow)
            .order_by(DocumentRow.updated_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_document(r) for r in rows.all()]

    async def set_current_version(self, document_id: UUID, version_id: UUID, at: datetime) -> None:
        await self._s.execute(
            update(DocumentRow)
            .where(DocumentRow.id == document_id)
            .values(current_version_id=version_id, updated_at=at)
        )

    async def delete_document(self, document_id: UUID) -> None:
        await self._s.execute(delete(DocumentRow).where(DocumentRow.id == document_id))

    async def add_version(self, v: DocumentVersion) -> None:
        await self._s.execute(
            insert(DocumentVersionRow).values(
                id=v.id,
                document_id=v.document_id,
                user_id=v.user_id,
                version_no=v.version_no,
                storage_key=v.storage_key,
                filename=v.filename,
                media_type=v.media_type.value,
                size_bytes=v.size_bytes,
                sha256=v.sha256,
                scan_status=v.scan_status.value,
                text_status=v.text_status.value,
                created_by=v.created_by,
                created_at=v.created_at,
            )
        )

    async def get_version(self, version_id: UUID) -> DocumentVersion | None:
        row = await self._s.scalar(
            select(DocumentVersionRow)
            .where(DocumentVersionRow.id == version_id)
            .execution_options(populate_existing=True)
        )
        return _version(row) if row else None

    async def versions(self, document_id: UUID) -> list[DocumentVersion]:
        rows = await self._s.scalars(
            select(DocumentVersionRow)
            .where(DocumentVersionRow.document_id == document_id)
            .order_by(DocumentVersionRow.version_no.desc())
            .execution_options(populate_existing=True)
        )
        return [_version(r) for r in rows.all()]

    async def next_version_no(self, document_id: UUID) -> int:
        current = await self._s.scalar(
            select(func.max(DocumentVersionRow.version_no)).where(
                DocumentVersionRow.document_id == document_id
            )
        )
        return int(current or 0) + 1

    async def used_bytes(self) -> int:
        # Infected files are deleted from storage, so they do not count against the quota.
        used = await self._s.scalar(
            select(func.coalesce(func.sum(DocumentVersionRow.size_bytes), 0)).where(
                DocumentVersionRow.scan_status != ScanStatus.INFECTED.value
            )
        )
        return int(used or 0)

    async def record_scan(
        self, version_id: UUID, result: ScanResult, at: datetime, text_status: TextStatus
    ) -> bool:
        done = await self._s.scalars(
            update(DocumentVersionRow)
            .where(
                DocumentVersionRow.id == version_id,
                DocumentVersionRow.scan_status == ScanStatus.PENDING.value,
            )
            .values(
                scan_status=result.status.value,
                scan_engine=result.engine,
                scan_signature=(result.signature or None) and result.signature[:200],
                scanned_at=at,
                text_status=text_status.value,
            )
            .returning(DocumentVersionRow.id)
        )
        return done.first() is not None

    async def record_text(
        self,
        version_id: UUID,
        status: TextStatus,
        *,
        text_key: str | None = None,
        chars: int | None = None,
        error: str | None = None,
    ) -> bool:
        done = await self._s.scalars(
            update(DocumentVersionRow)
            .where(
                DocumentVersionRow.id == version_id,
                DocumentVersionRow.text_status == TextStatus.PENDING.value,
            )
            .values(text_status=status.value, text_key=text_key, text_chars=chars, text_error=error)
            .returning(DocumentVersionRow.id)
        )
        return done.first() is not None
