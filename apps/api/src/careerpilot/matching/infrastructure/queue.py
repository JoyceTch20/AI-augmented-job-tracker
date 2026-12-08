"""Worker task: refresh one user's compatibility scores (at most one waiting per user)."""

from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext
from procrastinate.exceptions import AlreadyEnqueued

from careerpilot.matching.application.services import REFRESH_TASK, MatchingService

MATCHING_SERVICE_KEY = "matching_service"


def _service(context: JobContext) -> MatchingService:
    return cast(MatchingService, context.additional_context[MATCHING_SERVICE_KEY])


def register_matching_tasks(app: procrastinate.App) -> None:
    # Retried once: a refresh is idempotent (it only recomputes what is out of date).
    @app.task(name=REFRESH_TASK, pass_context=True, retry=1)
    async def refresh(context: JobContext, user_id: str) -> None:
        await _service(context).refresh(UUID(user_id))


class ProcrastinateMatchQueue:
    def __init__(self, app: procrastinate.App) -> None:
        self._app = app

    async def request_refresh(self, user_id: UUID) -> bool:
        # The queueing lock keeps one waiting refresh per user: a burst of imports, or a run
        # followed by a profile edit, costs one recomputation.
        task = self._app.configure_task(name=REFRESH_TASK, queueing_lock=f"match:{user_id}")
        try:
            await task.defer_async(user_id=str(user_id))
        except AlreadyEnqueued:
            return False
        return True
