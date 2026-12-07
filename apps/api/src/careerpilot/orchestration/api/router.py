import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from careerpilot.orchestration.application.services import WorkflowService
from careerpilot.orchestration.domain.runs import ActivityEvent, Run, RunStatus, Step
from careerpilot.shared.api.auth import Principal, current_principal

router = APIRouter(tags=["runs"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

STREAM_POLL_SECONDS = 1.0
STREAM_HEARTBEAT_SECONDS = 15.0
# Streams end after this long; EventSource reconnects with Last-Event-ID and re-authenticates,
# so a revoked session stops receiving events within this bound.
STREAM_MAX_SECONDS = 300.0


def _svc(request: Request) -> WorkflowService:
    return cast(WorkflowService, request.app.state.workflows)


class StartRunIn(BaseModel):
    # Phase 0 exposes only the demo workflow; real workflows are started by their own endpoints.
    workflow: Literal["demo_approval"]
    input: dict[str, Any] = Field(default_factory=dict)


class StepOut(BaseModel):
    node: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    error: dict[str, Any] | None


class RunOut(BaseModel):
    id: UUID
    workflow: str
    status: RunStatus
    input: dict[str, Any]
    output: dict[str, Any] | None
    error: dict[str, Any] | None
    waiting_for: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
    finished_at: datetime | None
    steps: list[StepOut] | None = None


def _run_out(run: Run, steps: list[Step] | None = None) -> RunOut:
    return RunOut(
        id=run.id,
        workflow=run.workflow,
        status=run.status,
        input=run.input,
        output=run.output,
        error=run.error,
        waiting_for=run.waiting_for,
        created_at=run.created_at,
        updated_at=run.updated_at,
        finished_at=run.finished_at,
        steps=None
        if steps is None
        else [
            StepOut(
                node=s.node,
                status=s.status.value,
                started_at=s.started_at,
                finished_at=s.finished_at,
                error=s.error,
            )
            for s in steps
        ],
    )


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_run(body: StartRunIn, request: Request, user: CurrentUser) -> RunOut:
    return _run_out(await _svc(request).start(user.user_id, body.workflow, body.input))


@router.get("/runs")
async def list_runs(
    request: Request,
    user: CurrentUser,
    status: RunStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[RunOut]:
    return [_run_out(r) for r in await _svc(request).list_runs(user.user_id, status, limit)]


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, request: Request, user: CurrentUser) -> RunOut:
    run, steps = await _svc(request).get(user.user_id, run_id)
    return _run_out(run, steps)


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: UUID, request: Request, user: CurrentUser) -> RunOut:
    return _run_out(await _svc(request).cancel(user.user_id, run_id))


def format_sse(event: ActivityEvent) -> str:
    data = json.dumps({"type": event.type, **event.payload, "at": event.created_at.isoformat()})
    return f"id: {event.id}\nevent: {event.type}\ndata: {data}\n\n"


async def event_stream(
    fetch: Callable[[int], Awaitable[list[ActivityEvent]]],
    last_id: int,
    is_disconnected: Callable[[], Awaitable[bool]],
    *,
    poll: float = STREAM_POLL_SECONDS,
    heartbeat: float = STREAM_HEARTBEAT_SECONDS,
    max_seconds: float = STREAM_MAX_SECONDS,
) -> AsyncIterator[str]:
    """Poll the user's outbox and yield SSE frames. Tested directly (no HTTP needed)."""
    started = last_beat = time.monotonic()
    yield "retry: 3000\n\n"
    while time.monotonic() - started < max_seconds:
        if await is_disconnected():
            return
        for event in await fetch(last_id):
            last_id = event.id
            yield format_sse(event)
        if time.monotonic() - last_beat >= heartbeat:
            last_beat = time.monotonic()
            yield ": keep-alive\n\n"
        await asyncio.sleep(poll)


@router.get("/events/stream", response_class=StreamingResponse)
async def stream_events(
    request: Request,
    user: CurrentUser,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
    since: Annotated[int | None, Query(ge=0)] = None,
) -> StreamingResponse:
    svc = _svc(request)
    start_from = since
    if start_from is None and last_event_id is not None and last_event_id.isdigit():
        start_from = int(last_event_id)
    if start_from is None:
        # A fresh stream only delivers new events; history is available via GET /activity.
        start_from = await svc.latest_event_id(user.user_id)

    async def fetch(after: int) -> list[ActivityEvent]:
        return await svc.events_after(user.user_id, after)

    return StreamingResponse(
        event_stream(fetch, start_from, request.is_disconnected),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class ActivityOut(BaseModel):
    id: int
    type: str
    payload: dict[str, Any]
    created_at: datetime


@router.get("/activity")
async def activity(
    request: Request,
    user: CurrentUser,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[ActivityOut]:
    events = await _svc(request).events_after(user.user_id, after, limit)
    return [
        ActivityOut(id=e.id, type=e.type, payload=e.payload, created_at=e.created_at)
        for e in events
    ]
