from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.orchestration.application.services import OrchestrationRepos
from careerpilot.orchestration.domain.runs import ActivityEvent, Run, RunStatus, Step, StepStatus
from careerpilot.orchestration.infrastructure.models import (
    OutboxEventRow,
    WorkflowRunRow,
    WorkflowStepRow,
)
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.infrastructure.db import SqlTx

_RUN_FIELDS = (
    "workflow",
    "status",
    "input",
    "output",
    "error",
    "waiting_for",
    "created_at",
    "updated_at",
    "started_at",
    "finished_at",
)


def _to_run(r: WorkflowRunRow) -> Run:
    return Run(
        id=r.id,
        user_id=r.user_id,
        workflow=r.workflow,
        status=RunStatus(r.status),
        input=r.input,
        created_at=r.created_at,
        updated_at=r.updated_at,
        output=r.output,
        error=r.error,
        waiting_for=r.waiting_for,
        started_at=r.started_at,
        finished_at=r.finished_at,
    )


def _values(run: Run) -> dict[str, Any]:
    values = {f: getattr(run, f) for f in _RUN_FIELDS}
    values["status"] = run.status.value
    return values


class SqlRunRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, run: Run) -> None:
        await self._s.execute(
            insert(WorkflowRunRow).values(id=run.id, user_id=run.user_id, **_values(run))
        )

    async def get(self, run_id: UUID) -> Run | None:
        row = await self._s.scalar(select(WorkflowRunRow).where(WorkflowRunRow.id == run_id))
        return _to_run(row) if row else None

    async def list_runs(self, status: RunStatus | None, limit: int) -> list[Run]:
        q = select(WorkflowRunRow).order_by(WorkflowRunRow.created_at.desc()).limit(limit)
        if status is not None:
            q = q.where(WorkflowRunRow.status == status.value)
        return [_to_run(r) for r in (await self._s.scalars(q)).all()]

    async def save(self, run: Run) -> None:
        await self._s.execute(
            update(WorkflowRunRow).where(WorkflowRunRow.id == run.id).values(**_values(run))
        )

    async def steps(self, run_id: UUID) -> list[Step]:
        rows = await self._s.scalars(
            select(WorkflowStepRow)
            .where(WorkflowStepRow.run_id == run_id)
            .order_by(WorkflowStepRow.id)
        )
        return [
            Step(
                id=r.id,
                run_id=r.run_id,
                node=r.node,
                status=StepStatus(r.status),
                started_at=r.started_at,
                finished_at=r.finished_at,
                error=r.error,
            )
            for r in rows.all()
        ]

    async def start_step(self, run_id: UUID, user_id: UUID, node: str, at: datetime) -> int:
        result = await self._s.execute(
            insert(WorkflowStepRow)
            .values(
                run_id=run_id,
                user_id=user_id,
                node=node,
                status=StepStatus.RUNNING.value,
                started_at=at,
            )
            .returning(WorkflowStepRow.id)
        )
        return int(result.scalar_one())

    async def finish_step(
        self, step_id: int, status: StepStatus, at: datetime, error: dict[str, Any] | None
    ) -> None:
        await self._s.execute(
            update(WorkflowStepRow)
            .where(WorkflowStepRow.id == step_id)
            .values(status=status.value, finished_at=at, error=error)
        )


class SqlActivityFeed:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int:
        result = await self._s.execute(
            insert(OutboxEventRow)
            .values(user_id=user_id, type=type_, payload=payload, created_at=func.now())
            .returning(OutboxEventRow.id)
        )
        return int(result.scalar_one())

    async def after(self, last_id: int, limit: int) -> list[ActivityEvent]:
        rows = await self._s.scalars(
            select(OutboxEventRow)
            .where(OutboxEventRow.id > last_id)
            .order_by(OutboxEventRow.id)
            .limit(limit)
        )
        return [ActivityEvent(r.id, r.type, r.payload, r.created_at) for r in rows.all()]

    async def latest_id(self) -> int:
        value = await self._s.scalar(select(func.max(OutboxEventRow.id)))
        return int(value or 0)


def _session(tx: Tx) -> AsyncSession:
    return cast(SqlTx, tx).session


SQL_ORCHESTRATION_REPOS = OrchestrationRepos(
    runs=lambda tx: SqlRunRepository(_session(tx)),
    feed=lambda tx: SqlActivityFeed(_session(tx)),
)
