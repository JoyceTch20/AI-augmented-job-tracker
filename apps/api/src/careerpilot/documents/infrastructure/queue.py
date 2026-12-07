"""Worker tasks for documents: security scan, then text extraction."""

from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext

from careerpilot.documents.application.ports import ScannerUnavailableError
from careerpilot.documents.application.services import EXTRACT_TASK, SCAN_TASK, DocumentService

DOCUMENT_SERVICE_KEY = "document_service"

# While ClamAV is unreachable (e.g. still loading signatures), retry after 4 s, 16 s, 64 s,
# ~4 min, ~17 min and ~68 min: about 1.5 h in all before the file is marked as not checked.
SCAN_RETRIES = 6
SCAN_RETRY = procrastinate.RetryStrategy(
    max_attempts=SCAN_RETRIES, exponential_wait=4, retry_exceptions={ScannerUnavailableError}
)


def _service(context: JobContext) -> DocumentService:
    return cast(DocumentService, context.additional_context[DOCUMENT_SERVICE_KEY])


def register_document_tasks(app: procrastinate.App) -> None:
    @app.task(name=SCAN_TASK, pass_context=True, retry=SCAN_RETRY)
    async def scan_document(context: JobContext, user_id: str, version_id: str) -> None:
        last_attempt = context.job.attempts >= SCAN_RETRIES  # attempts: earlier runs of this job
        await _service(context).scan(UUID(user_id), UUID(version_id), last_attempt=last_attempt)

    @app.task(name=EXTRACT_TASK, pass_context=True, retry=False)
    async def extract_document_text(context: JobContext, user_id: str, version_id: str) -> None:
        await _service(context).extract_text(UUID(user_id), UUID(version_id))
