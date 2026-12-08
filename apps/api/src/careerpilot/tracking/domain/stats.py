"""Pipeline statistics, computed from status events only (ADR-0015).

Every number can be traced back to events: the funnel counts applications that ever reached a
stage, so moving on later never erases an earlier stage.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import pairwise
from statistics import median
from uuid import UUID

from careerpilot.tracking.domain.applications import RESPONDED, Event, Status

FUNNEL = (
    Status.QUALIFIED,
    Status.READY_TO_APPLY,
    Status.SUBMITTED,
    Status.INTERVIEW,
    Status.OFFER_RECEIVED,
)


@dataclass(frozen=True, slots=True)
class StageTime:
    status: Status
    median_days: float
    samples: int  # closed intervals measured


@dataclass(frozen=True, slots=True)
class Stats:
    total: int
    open: int
    by_status: dict[Status, int]
    funnel: list[tuple[Status, int]]
    submitted: int
    responded: int
    response_rate: float | None  # None when nothing was submitted
    time_in_stage: list[StageTime]


def _by_app(events: Iterable[Event]) -> dict[UUID, list[Event]]:
    grouped: dict[UUID, list[Event]] = defaultdict(list)
    for e in events:
        grouped[e.application_id].append(e)
    for items in grouped.values():
        items.sort(key=lambda e: (e.created_at, str(e.id)))
    return grouped


def compute(current: Sequence[Status], events: Iterable[Event]) -> Stats:
    """`current`: each application's status now. `events`: all their status events."""
    grouped = _by_app(events)
    furthest: list[int] = []
    durations: dict[Status, list[float]] = defaultdict(list)
    submitted = responded = 0
    for items in grouped.values():
        seen = {e.to_status for e in items}
        if seen & RESPONDED:
            seen.add(Status.SUBMITTED)  # a response means it was sent, even if never marked
        furthest.append(max((i for i, s in enumerate(FUNNEL) if s in seen), default=0))
        if Status.SUBMITTED in seen:
            submitted += 1
            if seen & RESPONDED:
                responded += 1
        for prev, nxt in pairwise(items):
            days = (nxt.created_at - prev.created_at).total_seconds() / 86400
            durations[prev.to_status].append(days)
    # Each application counts at every stage up to the furthest one it reached: one that went
    # straight to submitted still counts as qualified and ready to apply.
    funnel = [(stage, sum(1 for f in furthest if f >= i)) for i, stage in enumerate(FUNNEL)]
    by_status: dict[Status, int] = defaultdict(int)
    for status in current:
        by_status[status] += 1
    return Stats(
        total=len(current),
        open=sum(n for s, n in by_status.items() if s is not Status.CLOSED),
        by_status=dict(by_status),
        funnel=funnel,
        submitted=submitted,
        responded=responded,
        response_rate=round(responded / submitted, 3) if submitted else None,
        time_in_stage=[
            StageTime(s, round(median(v), 1), len(v)) for s in Status if (v := durations.get(s))
        ],
    )


def days_since(when: datetime, now: datetime) -> int:
    return max(0, (now - when).days)
