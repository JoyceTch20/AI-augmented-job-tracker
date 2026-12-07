import asyncio
from datetime import UTC, datetime

import pytest

from careerpilot.orchestration.api.router import event_stream, format_sse
from careerpilot.orchestration.domain.runs import (
    ALLOWED_TRANSITIONS,
    TERMINAL,
    ActivityEvent,
    RunStatus,
    ensure_transition,
)
from careerpilot.shared.errors import ConflictError


def test_terminal_states_have_no_exits() -> None:
    for status in TERMINAL:
        assert ALLOWED_TRANSITIONS[status] == frozenset()
    assert set(ALLOWED_TRANSITIONS) == set(RunStatus)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (RunStatus.SUCCEEDED, RunStatus.RUNNING),
        (RunStatus.QUEUED, RunStatus.WAITING_USER),
        (RunStatus.CANCELLED, RunStatus.QUEUED),
    ],
)
def test_illegal_transitions(current: RunStatus, target: RunStatus) -> None:
    with pytest.raises(ConflictError):
        ensure_transition(current, target)


def test_waiting_run_can_resume_or_cancel() -> None:
    ensure_transition(RunStatus.WAITING_USER, RunStatus.RUNNING)
    ensure_transition(RunStatus.WAITING_USER, RunStatus.CANCELLED)


def _event(i: int) -> ActivityEvent:
    return ActivityEvent(
        i, "run.status", {"run_id": "r", "status": "running"}, datetime(2026, 12, 7, tzinfo=UTC)
    )


def test_sse_frame_format() -> None:
    frame = format_sse(_event(7))
    assert frame.startswith("id: 7\nevent: run.status\ndata: {")
    assert frame.endswith("\n\n")


async def test_event_stream_delivers_in_order_then_ends() -> None:
    batches = [[_event(1), _event(2)], [], [_event(3)]]
    seen_after: list[int] = []

    async def fetch(after: int) -> list[ActivityEvent]:
        seen_after.append(after)
        return batches.pop(0) if batches else []

    async def connected() -> bool:
        return False

    frames = [
        f
        async for f in event_stream(
            fetch, 0, connected, poll=0.001, heartbeat=0.002, max_seconds=0.05
        )
    ]
    ids = [f.split("\n")[0] for f in frames if f.startswith("id:")]
    assert frames[0].startswith("retry:")
    assert ids == ["id: 1", "id: 2", "id: 3"]
    assert seen_after[:3] == [0, 2, 2]  # resumes after the last delivered id
    assert any(f.startswith(": keep-alive") for f in frames)


async def test_event_stream_stops_on_disconnect() -> None:
    async def fetch(after: int) -> list[ActivityEvent]:
        return []

    async def disconnected() -> bool:
        return True

    frames = [f async for f in event_stream(fetch, 0, disconnected, poll=0.001)]
    assert frames == ["retry: 3000\n\n"]
    await asyncio.sleep(0)
