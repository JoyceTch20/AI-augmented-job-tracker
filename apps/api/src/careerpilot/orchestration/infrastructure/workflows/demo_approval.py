"""Demo workflow: proves the approval round trip end to end with no external side effect.

prepare -> request_approval -> await_decision (interrupt) -> execute

`request_approval` and `await_decision` are separate nodes on purpose: LangGraph re-runs the
interrupted node from the start when resuming, so the node that creates the approval must not
be the one that pauses.
"""

from collections.abc import Callable, Mapping
from typing import Any, TypedDict, cast
from uuid import UUID

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from careerpilot.governance.application.services import GovernanceService
from careerpilot.governance.domain.authorization import DecisionKind
from careerpilot.orchestration.domain.runs import Run
from careerpilot.orchestration.infrastructure.engine import Node

ACTION = "demo.echo"


class DemoState(TypedDict, total=False):
    message: str
    payload: dict[str, Any]
    approval_id: str | None
    decision: str
    result: dict[str, Any]


class WorkflowDeniedError(Exception):
    pass


async def _echo(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {"echo": payload.get("message", ""), "delivered": False}


class DemoApprovalWorkflow:
    name = "demo_approval"

    def __init__(self, governance: GovernanceService) -> None:
        self._gov = governance

    def initial_state(self, run: Run) -> dict[str, Any]:
        return {"message": str(run.input.get("message", ""))[:500]}

    def output(self, state: dict[str, Any]) -> dict[str, Any]:
        return {"decision": state.get("decision"), "result": state.get("result")}

    def build(self, run: Run, node: Callable[[str, Node], Node]) -> StateGraph[Any]:
        gov, user_id, run_id = self._gov, run.user_id, run.id

        async def prepare(state: dict[str, Any]) -> dict[str, Any]:
            return {"payload": {"message": state["message"]}}

        async def request_approval(state: dict[str, Any]) -> dict[str, Any]:
            outcome = await gov.authorize(
                user_id,
                ACTION,
                state["payload"],
                actor="agent:orchestrator",
                run_id=run_id,
                preview={"summary": "Demo action. Nothing leaves CareerPilot."},
            )
            if outcome.decision.kind is DecisionKind.DENY:
                raise WorkflowDeniedError(outcome.decision.reason)
            if outcome.decision.kind is DecisionKind.ALLOW:
                return {"approval_id": None, "decision": "allowed"}
            return {"approval_id": str(outcome.approval_id)}

        async def await_decision(state: dict[str, Any]) -> dict[str, Any]:
            answer = interrupt({"kind": "approval", "approval_id": state["approval_id"]})
            return {"decision": str(answer["decision"])}

        async def execute(state: dict[str, Any]) -> dict[str, Any]:
            if state["decision"] == "reject":
                return {"result": {"status": "rejected_by_user"}}
            if state.get("approval_id") is None:
                return {"result": await _echo(state["payload"])}
            result = await gov.execute_approved(
                user_id, UUID(state["approval_id"]), _echo, actor="agent:orchestrator"
            )
            return {"result": result}

        def after_request(state: dict[str, Any]) -> str:
            return "execute" if state.get("approval_id") is None else "await_decision"

        graph: StateGraph[Any] = StateGraph(DemoState)
        nodes: dict[str, Node] = {
            "prepare": prepare,
            "request_approval": request_approval,
            "await_decision": await_decision,
            "execute": execute,
        }
        for name, fn in nodes.items():
            # LangGraph's overloads cannot type a wrapped node; the wrapper keeps the signature.
            graph.add_node(name, cast(Any, node(name, fn)))
        graph.add_edge(START, "prepare")
        graph.add_edge("prepare", "request_approval")
        graph.add_conditional_edges(
            "request_approval", after_request, ["execute", "await_decision"]
        )
        graph.add_edge("await_decision", "execute")
        graph.add_edge("execute", END)
        return graph
