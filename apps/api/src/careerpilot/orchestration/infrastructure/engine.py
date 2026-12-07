"""LangGraph adapter: compiles a workflow graph per invocation and checkpoints it in Postgres.

Graphs are built per call with their dependencies bound in closures, so nothing
non-serialisable ever goes into the checkpointed state or config. The thread id is the run id;
checkpoints are only reachable through a run the user can see (runs are under RLS).
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph.state import CompiledStateGraph, StateGraph
from langgraph.types import Command

from careerpilot.orchestration.application.ports import StepRecorder
from careerpilot.orchestration.domain.runs import EngineResult, Run, StepStatus

Node = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


class WorkflowDefinition(Protocol):
    name: str

    def build(self, run: Run, node: Callable[[str, Node], Node]) -> StateGraph[Any]:
        """Return the (uncompiled) graph. Wrap every node function with `node(name, fn)`."""
        ...

    def initial_state(self, run: Run) -> dict[str, Any]: ...

    def output(self, state: dict[str, Any]) -> dict[str, Any]: ...


def recorded(recorder: StepRecorder) -> Callable[[str, Node], Node]:
    def wrap(name: str, fn: Node) -> Node:
        async def run_node(state: dict[str, Any]) -> dict[str, Any]:
            step_id = await recorder.started(name)
            try:
                result = await fn(state)
            except GraphInterrupt:
                await recorder.finished(step_id, StepStatus.WAITING, None)
                raise
            except Exception as exc:
                await recorder.finished(step_id, StepStatus.FAILED, {"type": type(exc).__name__})
                raise
            await recorder.finished(step_id, StepStatus.SUCCEEDED, None)
            return result

        return run_node

    return wrap


class LangGraphEngine:
    def __init__(self, workflows: Mapping[str, WorkflowDefinition]) -> None:
        self._checkpointer: BaseCheckpointSaver[Any] | None = None
        self._workflows = dict(workflows)

    def use_checkpointer(self, checkpointer: BaseCheckpointSaver[Any]) -> None:
        """Attached at startup: the Postgres saver must be created inside the event loop."""
        self._checkpointer = checkpointer

    def knows(self, workflow: str) -> bool:
        return workflow in self._workflows

    async def start(self, run: Run, recorder: StepRecorder) -> EngineResult:
        definition = self._workflows[run.workflow]
        return await self._invoke(definition, run, recorder, definition.initial_state(run))

    async def resume(self, run: Run, value: dict[str, Any], recorder: StepRecorder) -> EngineResult:
        definition = self._workflows[run.workflow]
        return await self._invoke(definition, run, recorder, Command(resume=value))

    async def _invoke(
        self, definition: WorkflowDefinition, run: Run, recorder: StepRecorder, payload: Any
    ) -> EngineResult:
        if self._checkpointer is None:
            raise RuntimeError("LangGraphEngine used before a checkpointer was attached")
        graph: CompiledStateGraph[Any] = definition.build(run, recorded(recorder)).compile(
            checkpointer=self._checkpointer
        )
        config: RunnableConfig = {"configurable": {"thread_id": str(run.id)}}
        state: dict[str, Any] = await graph.ainvoke(payload, config)
        interrupts = state.get("__interrupt__") or []
        if interrupts:
            return EngineResult("interrupted", interrupt=dict(interrupts[0].value))
        return EngineResult("completed", output=definition.output(state))
