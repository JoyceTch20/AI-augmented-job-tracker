"""prepare_application: build a CV and letter draft, then wait for the user's review.

build -> await_review (interrupt) -> finish

Nodes are thin: the work is in the builder module, reached through `DraftSteps` (wired in the
composition root, so orchestration never imports the builder). `build` is idempotent: when a
resumed graph re-runs it, a draft that is no longer building is left alone.
"""

from collections.abc import Callable
from typing import Any, Protocol, TypedDict, cast
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from careerpilot.orchestration.domain.runs import Run
from careerpilot.orchestration.infrastructure.engine import Node


class DraftSteps(Protocol):
    async def build(self, user_id: UUID, draft_id: UUID) -> dict[str, str]: ...
    async def finish(self, user_id: UUID, draft_id: UUID, decision: str) -> dict[str, str]: ...


class PrepareState(TypedDict, total=False):
    draft_id: str
    built: dict[str, str]
    decision: str
    result: dict[str, str]


class PrepareApplicationWorkflow:
    name = "prepare_application"

    def __init__(self) -> None:
        self.steps: DraftSteps | None = None  # attached by the composition root

    def initial_state(self, run: Run) -> dict[str, Any]:
        return {"draft_id": str(UUID(str(run.input["draft_id"])))}

    def output(self, state: dict[str, Any]) -> dict[str, Any]:
        return {"draft_id": state.get("draft_id"), "result": state.get("result")}

    def build(self, run: Run, node: Callable[[str, Node], Node]) -> StateGraph[Any]:
        if self.steps is None:
            raise RuntimeError("prepare_application used before its steps were attached")
        steps, user_id = self.steps, run.user_id

        async def build(state: dict[str, Any]) -> dict[str, Any]:
            return {"built": await steps.build(user_id, UUID(state["draft_id"]))}

        async def await_review(state: dict[str, Any]) -> dict[str, Any]:
            answer = interrupt({"kind": "review", "draft_id": state["draft_id"]})
            return {"decision": str(answer["decision"])}

        async def finish(state: dict[str, Any]) -> dict[str, Any]:
            return {
                "result": await steps.finish(user_id, UUID(state["draft_id"]), state["decision"])
            }

        graph: StateGraph[Any] = StateGraph(PrepareState)
        for name, fn in (("build", build), ("await_review", await_review), ("finish", finish)):
            graph.add_node(name, cast(Any, node(name, fn)))
        graph.add_edge(START, "build")
        graph.add_edge("build", "await_review")
        graph.add_edge("await_review", "finish")
        graph.add_edge("finish", END)
        return graph
