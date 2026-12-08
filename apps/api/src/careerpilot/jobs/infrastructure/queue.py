"""Worker tasks: one user's discovery run, and the hourly check for daily runs that are due."""

from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext

from careerpilot.jobs.application.services import DISCOVER_TASK, JobsService

JOBS_SERVICE_KEY = "jobs_service"
SCHEDULE_TASK = "jobs:schedule_due"


def _service(context: JobContext) -> JobsService:
    return cast(JobsService, context.additional_context[JOBS_SERVICE_KEY])


def register_job_tasks(app: procrastinate.App) -> None:
    # Not retried: a run records per-board errors itself, and boards are read again tomorrow.
    @app.task(name=DISCOVER_TASK, pass_context=True, retry=False, queueing_lock=None)
    async def discover(context: JobContext, user_id: str, run_id: str) -> None:
        await _service(context).run_discovery(UUID(user_id), UUID(run_id))

    @app.periodic(cron="17 * * * *", periodic_id="jobs-daily-discovery")
    @app.task(name=SCHEDULE_TASK, pass_context=True, retry=False)
    async def schedule_due(context: JobContext, timestamp: int) -> None:
        await _service(context).schedule_due()
