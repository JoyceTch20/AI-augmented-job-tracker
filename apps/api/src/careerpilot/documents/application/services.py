"""Document use cases: upload, security scan, text extraction, download, deletion.

Upload stores the bytes and returns at once; scanning and text extraction run in the worker.
Nothing reads a file's content before it has been scanned clean.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID

import structlog

from careerpilot.documents.application.ports import (
    DocumentRepository,
    EventPublisher,
    JobQueue,
    MalwareScanner,
    ObjectStorage,
    ScannerUnavailableError,
    TextExtractionError,
    TextExtractor,
)
from careerpilot.documents.domain.documents import (
    Document,
    DocumentVersion,
    ScanResult,
    ScanStatus,
    TextStatus,
    storage_key,
)
from careerpilot.documents.domain.files import (
    TEXT_EXTRACTABLE,
    USER_QUOTA_BYTES,
    DocumentKind,
    MediaType,
    accept_file,
    display_filename,
)
from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import NotFoundError, ValidationFailedError
from careerpilot.shared.ids import uuid7

SCAN_TASK = "documents:scan"
EXTRACT_TASK = "documents:extract_text"
MAX_TEXT_CHARS = 100_000

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class DocumentRepos:
    documents: Callable[[Tx], DocumentRepository]
    events: Callable[[Tx], EventPublisher]
    audit: Callable[[Tx], AuditLog]


@dataclass(frozen=True, slots=True)
class DocumentView:
    document: Document
    versions: list[DocumentVersion]  # newest first

    @property
    def current(self) -> DocumentVersion | None:
        return next(
            (v for v in self.versions if v.id == self.document.current_version_id),
            self.versions[0] if self.versions else None,
        )


@dataclass(frozen=True, slots=True)
class FileContent:
    content: bytes
    media_type: MediaType
    filename: str


@dataclass(slots=True)
class DocumentService:
    tx: TxFactory
    repos: DocumentRepos
    storage: ObjectStorage
    scanner: MalwareScanner
    extractor: TextExtractor
    queue: JobQueue
    clock: Clock = utcnow

    # --- upload ----------------------------------------------------------------------

    async def upload(
        self,
        user_id: UUID,
        *,
        kind: DocumentKind,
        content: bytes,
        filename: str | None,
        title: str | None = None,
        document_id: UUID | None = None,
    ) -> DocumentView:
        """A new document, or a new version of `document_id` (same kind rules apply)."""
        now = self.clock()
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            existing = await repo.get_document(document_id) if document_id else None
            if document_id and existing is None:
                raise NotFoundError("Document not found", code="DOCUMENT_NOT_FOUND")
            kind = existing.kind if existing else kind
            media_type = accept_file(kind, content)
            if await repo.used_bytes() + len(content) > USER_QUOTA_BYTES:
                raise ValidationFailedError(
                    "Your storage is full (200 MB). Delete documents you no longer need.",
                    code="QUOTA_EXCEEDED",
                )
            name = display_filename(filename, media_type)
            document = existing or Document(
                id=uuid7(),
                user_id=user_id,
                kind=kind,
                title=(title or "").strip()[:200] or name,
                created_at=now,
                updated_at=now,
            )
            version_id = uuid7()
            version = DocumentVersion(
                id=version_id,
                document_id=document.id,
                user_id=user_id,
                version_no=await repo.next_version_no(document.id) if existing else 1,
                storage_key=storage_key(user_id, document.id, version_id),
                filename=name,
                media_type=media_type,
                size_bytes=len(content),
                sha256=hashlib.sha256(content).hexdigest(),
                scan_status=ScanStatus.PENDING,
                text_status=(
                    TextStatus.PENDING
                    if media_type in TEXT_EXTRACTABLE
                    else TextStatus.NOT_APPLICABLE
                ),
                created_by="user",
                created_at=now,
            )
            # Bytes first: if the transaction then fails, an orphan object is harmless and
            # removed below; the reverse (a row without bytes) would be a broken document.
            await self.storage.put(version.storage_key, content)
            try:
                if existing is None:
                    await repo.add_document(document)
                await repo.add_version(version)
                await repo.set_current_version(document.id, version.id, now)
                await self._audit(tx, user_id, "document.uploaded", document.id, version)
                await self._status_event(tx, version)
            except BaseException:
                await self.storage.delete(version.storage_key)
                raise
        await self.queue.enqueue(SCAN_TASK, user_id=str(user_id), version_id=str(version.id))
        return await self.get(user_id, document.id)

    # --- worker steps ----------------------------------------------------------------

    async def scan(
        self, user_id: UUID, version_id: UUID, *, last_attempt: bool = True
    ) -> ScanStatus:
        """Scan once. While the scanner is unreachable the version stays pending and this raises
        ScannerUnavailableError so the job is retried; on the last attempt it is marked FAILED.
        """
        async with self.tx(user_id) as tx:
            version = await self.repos.documents(tx).get_version(version_id)
        if version is None or version.scan_status is not ScanStatus.PENDING:
            return version.scan_status if version else ScanStatus.FAILED  # duplicate job
        content = await self.storage.get(version.storage_key)
        try:
            result = await self.scanner.scan(content)
        except ScannerUnavailableError:
            if not last_attempt:
                raise
            result = ScanResult(ScanStatus.FAILED, "unavailable")
        text_status = version.text_status
        if result.status is not ScanStatus.CLEAN and text_status is TextStatus.PENDING:
            text_status = TextStatus.NOT_APPLICABLE
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            if not await repo.record_scan(version_id, result, self.clock(), text_status):
                return result.status
            if result.status is ScanStatus.INFECTED:
                # Malware is not kept: the bytes go, the row stays as a visible record.
                await self.storage.delete(version.storage_key)
            await self._audit(
                tx,
                user_id,
                "document.scanned",
                version.document_id,
                version,
                outcome=result.status.value,
            )
            updated = await repo.get_version(version_id)
            if updated is not None:
                await self._status_event(tx, updated)
        if result.status is ScanStatus.CLEAN and text_status is TextStatus.PENDING:
            await self.queue.enqueue(EXTRACT_TASK, user_id=str(user_id), version_id=str(version_id))
        return result.status

    async def extract_text(self, user_id: UUID, version_id: UUID) -> TextStatus:
        async with self.tx(user_id) as tx:
            version = await self.repos.documents(tx).get_version(version_id)
        if version is None or version.text_status is not TextStatus.PENDING:
            return version.text_status if version else TextStatus.FAILED
        version.ensure_usable()
        content = await self.storage.get(version.storage_key)
        text_key: str | None = None
        try:
            text = (await self.extractor.extract(version.media_type, content))[:MAX_TEXT_CHARS]
            text_key = storage_key(user_id, version.document_id, version.id, "text.txt")
            await self.storage.put(text_key, text.encode("utf-8"))
            status, error, chars = TextStatus.DONE, None, len(text)
        except TextExtractionError as exc:
            log.info("document.text_failed", reason=exc.reason)
            status, error, chars = TextStatus.FAILED, exc.reason, None
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            await repo.record_text(version_id, status, text_key=text_key, chars=chars, error=error)
            updated = await repo.get_version(version_id)
            if updated is not None:
                await self._status_event(tx, updated)
        return status

    # --- reading -----------------------------------------------------------------------

    async def list_documents(self, user_id: UUID) -> list[DocumentView]:
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            return [DocumentView(d, await repo.versions(d.id)) for d in await repo.list_documents()]

    async def get(self, user_id: UUID, document_id: UUID) -> DocumentView:
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            document = await repo.get_document(document_id)
            if document is None:
                raise NotFoundError("Document not found", code="DOCUMENT_NOT_FOUND")
            return DocumentView(document, await repo.versions(document_id))

    async def content(self, user_id: UUID, document_id: UUID, version_id: UUID) -> FileContent:
        version = await self._version(user_id, document_id, version_id)
        version.ensure_usable()
        return FileContent(
            await self.storage.get(version.storage_key), version.media_type, version.filename
        )

    async def text(self, user_id: UUID, document_id: UUID, version_id: UUID) -> str:
        version = await self._version(user_id, document_id, version_id)
        version.ensure_usable()
        if version.text_status is not TextStatus.DONE or version.text_key is None:
            raise NotFoundError("No text was extracted from this file", code="TEXT_NOT_AVAILABLE")
        return (await self.storage.get(version.text_key)).decode("utf-8")

    async def delete(self, user_id: UUID, document_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            repo = self.repos.documents(tx)
            if await repo.get_document(document_id) is None:
                raise NotFoundError("Document not found", code="DOCUMENT_NOT_FOUND")
            versions = await repo.versions(document_id)
            await repo.delete_document(document_id)
            await self.repos.audit(tx).append(
                AuditEntry(
                    actor="user",
                    action="document.deleted",
                    outcome="success",
                    user_id=user_id,
                    target_type="document",
                    target_id=str(document_id),
                    data={"versions": str(len(versions))},
                )
            )
        # After commit: a failure here leaves unreachable bytes, never a dangling row.
        for v in versions:
            for key in (v.storage_key, v.text_key):
                if key:
                    await self.storage.delete(key)

    # --- helpers -------------------------------------------------------------------------

    async def _version(self, user_id: UUID, document_id: UUID, version_id: UUID) -> DocumentVersion:
        async with self.tx(user_id) as tx:
            version = await self.repos.documents(tx).get_version(version_id)
        if version is None or version.document_id != document_id:
            raise NotFoundError("Document not found", code="DOCUMENT_NOT_FOUND")
        return version

    async def _status_event(self, tx: Tx, v: DocumentVersion) -> None:
        await self.repos.events(tx).publish(
            v.user_id,
            "document.status",
            {
                "document_id": str(v.document_id),
                "version_id": str(v.id),
                "scan_status": v.scan_status.value,
                "text_status": v.text_status.value,
            },
        )

    async def _audit(
        self,
        tx: Tx,
        user_id: UUID,
        action: str,
        document_id: UUID,
        version: DocumentVersion,
        outcome: str = "success",
    ) -> None:
        await self.repos.audit(tx).append(
            AuditEntry(
                actor="user" if action == "document.uploaded" else "system",
                action=action,
                outcome=outcome,
                user_id=user_id,
                target_type="document",
                target_id=str(document_id),
                data={
                    "version": str(version.version_no),
                    "media_type": version.media_type.value,
                    "sha256": version.sha256,
                },
            )
        )
