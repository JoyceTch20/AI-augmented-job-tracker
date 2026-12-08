"""Run lifecycle: start, execute (worker), pause for the user, resume, cancel.

The service owns run status and the activity feed. The engine (LangGraph) only advances the
graph; it never decides run status.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from careerpilot.governance.domain.approvals import Approval, ApprovalStatus
from careerpilot.orchestration.application.ports import (
    ActivityFeed,
    JobQueue,
    RunRepository,
    StepRecorder,
    WorkflowEngine,
)
from careerpilot.orchestration.domain.runs import (
    TERMINAL,
    ActivityEvent,
    EngineResult,
    Run,
    RunStatus,
    Step,
    StepStatus,
    ensure_transition,
)
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import NotFoundError, ValidationFailedError
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)

TASK_NAMESPACE = "orchestration"  # task names are "<namespace>:<task>"
RUN_TASK = f"{TASK_NAMESPACE}:run_workflow"
RESUME_TASK = f"{TASK_NAMESPACE}:resume_workflow"


@dataclass(frozen=True, slots=True)
class OrchestrationRepos:
    runs: Callable[[Tx], RunRepository]
    feed: Callable[[Tx], ActivityFeed]


@dataclass(slots=True)
class _Recorder:
    """Records graph node steps, each in its own short transaction."""

    service: "WorkflowService"
    run: Run

    async def started(self, node: str) -> int:
        svc = self.service
        async with svc.tx(self.run.user_id) as tx:
            step_id = await svc.repos.runs(tx).start_step(
                self.run.id, self.run.user_id, node, svc.clock()
            )
            await svc.repos.feed(tx).publish(
                self.run.user_id,
                "run.step",
                {"run_id": str(self.run.id), "node": node, "status": "running"},
            )
        return step_id

    async def finished(
        self, step_id: int, status: StepStatus, error: dict[str, Any] | None
    ) -> None:
        svc = self.service
        async with svc.tx(self.run.user_id) as tx:
            await svc.repos.runs(tx).finish_step(step_id, status, svc.clock(), error)


@dataclass(slots=True)
class WorkflowService:
    tx: TxFactory
    repos: OrchestrationRepos
    queue: JobQueue
    engine: WorkflowEngine
    clock: Clock = utcnow

    # ----- API-facing ----------------------------------------------------------------------

    async def start(self, user_id: UUID, workflow: str, input_: dict[str, Any]) -> Run:
        if not self.engine.knows(workflow):
            raise ValidationFailedError(f"Unknown workflow '{workflow}'", code="UNKNOWN_WORKFLOW")
        now = self.clock()
        run = Run(
            id=uuid7(),
            user_id=user_id,
            workflow=workflow,
            status=RunStatus.QUEUED,
            input=input_,
            created_at=now,
            updated_at=now,
        )
        async with self.tx(user_id) as tx:
            await self.repos.runs(tx).add(run)
            await self._publish_status(tx, run)
        # Enqueued after commit: the worker must be able to see the run. If enqueueing fails the
        # run stays queued and is visible to the user (a sweeper re-enqueues stale runs later).
        await self.queue.enqueue(RUN_TASK, run_id=str(run.id), user_id=str(user_id))
        return run

    async def get(self, user_id: UUID, run_id: UUID) -> tuple[Run, list[Step]]:
        async with self.tx(user_id) as tx:
            repo = self.repos.runs(tx)
            run = await repo.get(run_id)
            if run is None:
                raise NotFoundError("Run not found")
            return run, await repo.steps(run_id)

    async def list_runs(
        self, user_id: UUID, status: RunStatus | None, limit: int = 50
    ) -> list[Run]:
        async with self.tx(user_id) as tx:
            return await self.repos.runs(tx).list_runs(status, limit)

    async def cancel(self, user_id: UUID, run_id: UUID) -> Run:
        async with self.tx(user_id) as tx:
            run = await self._load(tx, run_id)
            self._move(run, RunStatus.CANCELLED)
            await self.repos.runs(tx).save(run)
            await self._publish_status(tx, run)
        return run

    async def events_after(
        self, user_id: UUID, last_id: int, limit: int = 100
    ) -> list[ActivityEvent]:
        async with self.tx(user_id) as tx:
            return await self.repos.feed(tx).after(last_id, limit)

    async def latest_event_id(self, user_id: UUID) -> int:
        async with self.tx(user_id) as tx:
            return await self.repos.feed(tx).latest_id()

    # ----- worker-facing -------------------------------------------------------------------

    async def execute(self, user_id: UUID, run_id: UUID) -> None:
        run = await self._begin(user_id, run_id, expected=RunStatus.QUEUED)
        if run is None:
            return
        await self._finish(run, await self._safely(self.engine.start, run))

    async def resume(self, user_id: UUID, run_id: UUID, value: dict[str, Any]) -> None:
        run = await self._begin(user_id, run_id, expected=RunStatus.WAITING_USER)
        if run is None:
            return

        async def call(r: Run, recorder: StepRecorder) -> EngineResult:
            return await self.engine.resume(r, value, recorder)

        await self._finish(run, await self._safely(call, run))

    async def request_resume(self, user_id: UUID, run_id: UUID, decision: str) -> bool:
        """Ask for a run paused on a user review to continue. False when it is not waiting."""
        async with self.tx(user_id) as tx:
            run = await self.repos.runs(tx).get(run_id)
        if run is None or run.status is not RunStatus.WAITING_USER:
            return False
        await self.queue.enqueue(
            RESUME_TASK, run_id=str(run_id), user_id=str(user_id), decision=decision
        )
        return True

    async def on_approval_decided(self, approval: Approval) -> None:
        """Governance listener: resume the run that was waiting for this approval."""
        if approval.run_id is None:
            return
        async with self.tx(approval.user_id) as tx:
            run = await self.repos.runs(tx).get(approval.run_id)
        waiting = run is not None and run.status is RunStatus.WAITING_USER
        if not waiting or (run and (run.waiting_for or {}).get("approval_id") != str(approval.id)):
            return
        decision = "approve" if approval.status is ApprovalStatus.APPROVED else "reject"
        await self.queue.enqueue(
            RESUME_TASK,
            run_id=str(approval.run_id),
            user_id=str(approval.user_id),
            decision=decision,
        )

    # ----- internals -----------------------------------------------------------------------

    async def _safely(
        self, call: Callable[[Run, StepRecorder], Awaitable[EngineResult]], run: Run
    ) -> EngineResult:
        try:
            return await call(run, _Recorder(self, run))
        except Exception as exc:  # engine bugs must not leave the run "running" forever
            log.exception("workflow_engine_error", run_id=str(run.id))
            return EngineResult("failed", error={"type": type(exc).__name__})

    async def _begin(self, user_id: UUID, run_id: UUID, *, expected: RunStatus) -> Run | None:
        async with self.tx(user_id) as tx:
            run = await self.repos.runs(tx).get(run_id)
            if run is None or run.status is not expected:
                # Duplicate delivery, cancelled meanwhile, or already advanced: nothing to do.
                log.info(
                    "run_skipped", run_id=str(run_id), status=run.status.value if run else None
                )
                return None
            self._move(run, RunStatus.RUNNING)
            if run.started_at is None:
                run.started_at = run.updated_at
            run.waiting_for = None
            await self.repos.runs(tx).save(run)
            await self._publish_status(tx, run)
        return run

    async def _finish(self, run: Run, result: EngineResult) -> None:
        async with self.tx(run.user_id) as tx:
            current = await self._load(tx, run.id)
            if current.status is RunStatus.CANCELLED:
                return  # cancelled while the engine was running: keep the cancellation
            if result.outcome == "interrupted":
                self._move(current, RunStatus.WAITING_USER)
                current.waiting_for = result.interrupt
            elif result.outcome == "completed":
                self._move(current, RunStatus.SUCCEEDED)
                current.output = result.output
            else:
                self._move(current, RunStatus.FAILED)
                current.error = result.error
            await self.repos.runs(tx).save(current)
            await self._publish_status(tx, current)

    async def _load(self, tx: Tx, run_id: UUID) -> Run:
        run = await self.repos.runs(tx).get(run_id)
        if run is None:
            raise NotFoundError("Run not found")
        return run

    def _move(self, run: Run, target: RunStatus) -> None:
        ensure_transition(run.status, target)
        now = self.clock()
        run.status, run.updated_at = target, now
        if target in TERMINAL:
            run.finished_at = now

    async def _publish_status(self, tx: Tx, run: Run) -> None:
        await self.repos.feed(tx).publish(
            run.user_id,
            "run.status",
            {
                "run_id": str(run.id),
                "workflow": run.workflow,
                "status": run.status.value,
                "waiting_for": run.waiting_for,
            },
        )
