"""Worker task: render an edited version in the background."""

import contextlib
from typing import cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext
from procrastinate.exceptions import AlreadyEnqueued

from careerpilot.builder.application.services import RENDER_TASK, BuilderService

BUILDER_SERVICE_KEY = "builder_service"


def _service(context: JobContext) -> BuilderService:
    return cast(BuilderService, context.additional_context[BUILDER_SERVICE_KEY])


def register_builder_tasks(app: procrastinate.App) -> None:
    # Not retried: a failed compile is recorded on the version, and the user can edit again.
    @app.task(name=RENDER_TASK, pass_context=True, retry=False)
    async def render(context: JobContext, user_id: str, version_id: str) -> None:
        await _service(context).render(UUID(user_id), UUID(version_id))


class ProcrastinateRenderQueue:
    def __init__(self, app: procrastinate.App) -> None:
        self._app = app

    async def render(self, user_id: UUID, version_id: UUID) -> None:
        task = self._app.configure_task(name=RENDER_TASK, queueing_lock=f"render:{version_id}")
        with contextlib.suppress(AlreadyEnqueued):  # already waiting: one render is enough
            await task.defer_async(user_id=str(user_id), version_id=str(version_id))
