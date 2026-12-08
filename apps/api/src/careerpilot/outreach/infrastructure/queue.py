"""Worker task: run an approved Gmail action, at most once."""

import contextlib
from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext
from procrastinate.exceptions import AlreadyEnqueued

from careerpilot.outreach.application.services import EXECUTE_TASK, OutreachService

OUTREACH_SERVICE_KEY = "outreach_service"


def _service(context: JobContext) -> OutreachService:
    return cast(OutreachService, context.additional_context[OUTREACH_SERVICE_KEY])


def register_outreach_tasks(app: procrastinate.App) -> None:
    # Never retried: governance claims the approval before calling Gmail, so a retry could not
    # send twice anyway, but a failed send is recorded and you decide what to do next.
    @app.task(name=EXECUTE_TASK, pass_context=True, retry=False)
    async def execute(context: JobContext, user_id: str, approval_id: str) -> None:
        await _service(context).execute(UUID(user_id), UUID(approval_id))


class ProcrastinateSendQueue:
    def __init__(self, app: procrastinate.App) -> None:
        self._app = app

    async def execute(self, user_id: UUID, approval_id: UUID) -> None:
        task = self._app.configure_task(name=EXECUTE_TASK, queueing_lock=f"outreach:{approval_id}")
        with contextlib.suppress(AlreadyEnqueued):
            await task.defer_async(user_id=str(user_id), approval_id=str(approval_id))
