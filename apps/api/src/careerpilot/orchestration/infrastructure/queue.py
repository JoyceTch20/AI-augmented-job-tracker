"""Postgres-backed task queue (procrastinate) and the worker tasks.

Tasks are thin: they parse ids and call WorkflowService, received through the worker's
`additional_context` (no global state). Tasks are registered per App instance (a module-level
Blueprint would be re-namespaced every time an App is built, e.g. once per test).
"""

from typing import Any, cast
from uuid import UUID

import procrastinate
from procrastinate import JobContext

from careerpilot.orchestration.application.services import (
    RESUME_TASK,
    RUN_TASK,
    WorkflowService,
)

SERVICE_KEY = "workflow_service"


def _service(context: JobContext) -> WorkflowService:
    return cast(WorkflowService, context.additional_context[SERVICE_KEY])


def build_queue_app(connector: procrastinate.BaseConnector) -> procrastinate.App:
    app = procrastinate.App(connector=connector)

    @app.task(name=RUN_TASK, pass_context=True, retry=False)
    async def run_workflow(context: JobContext, run_id: str, user_id: str) -> None:
        await _service(context).execute(UUID(user_id), UUID(run_id))

    @app.task(name=RESUME_TASK, pass_context=True, retry=False)
    async def resume_workflow(
        context: JobContext, run_id: str, user_id: str, decision: str
    ) -> None:
        await _service(context).resume(UUID(user_id), UUID(run_id), {"decision": decision})

    return app


class ProcrastinateQueue:
    def __init__(self, app: procrastinate.App) -> None:
        self._app = app

    async def enqueue(self, task: str, **kwargs: str) -> None:
        await self._app.configure_task(name=task).defer_async(**cast(dict[str, Any], kwargs))
