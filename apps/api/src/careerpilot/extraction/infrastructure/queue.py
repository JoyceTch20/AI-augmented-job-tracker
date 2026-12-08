"""Worker task: one CV extraction run."""

from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext

from careerpilot.extraction.application.services import EXTRACT_CV_TASK, ExtractionService

EXTRACTION_SERVICE_KEY = "extraction_service"


def register_extraction_tasks(app: procrastinate.App) -> None:
    # No job-level retry: the SDK already retries transient provider errors, and a retry here
    # could bill the same CV twice. The run records the failure; the user can start it again.
    @app.task(name=EXTRACT_CV_TASK, pass_context=True, retry=False)
    async def extract_cv(context: JobContext, user_id: str, run_id: str) -> None:
        service = cast(ExtractionService, context.additional_context[EXTRACTION_SERVICE_KEY])
        await service.run(UUID(user_id), UUID(run_id))
