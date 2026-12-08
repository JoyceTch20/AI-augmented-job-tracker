"""Tracking domain: the transition table, builder sync, apply method, answers, statistics."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from careerpilot.shared.errors import ConflictError, ValidationFailedError
from careerpilot.tracking.domain.applications import (
    PRE_SUBMISSION,
    TRANSITIONS,
    Actor,
    Application,
    ApplyMethod,
    CloseReason,
    Event,
    Status,
    allowed,
    apply_move,
    draft_path,
    plan_move,
    user_moves,
)
from careerpilot.tracking.domain.package import checklist, detect_method, prepared_answers
from careerpilot.tracking.domain.stats import FUNNEL, compute

S = Status
T0 = datetime(2026, 1, 1, tzinfo=UTC)


def app(status: Status) -> Application:
    return Application(uuid4(), uuid4(), uuid4(), status, T0, T0, T0)


# --- the table ------------------------------------------------------------------------------


def test_every_status_has_a_row_and_closed_is_terminal() -> None:
    assert set(TRANSITIONS) == set(Status)
    assert TRANSITIONS[S.CLOSED] == {}
    for src, moves in TRANSITIONS.items():
        assert src not in moves, f"{src} moves to itself"


def test_every_status_is_reachable_from_qualified() -> None:
    seen, todo = {S.QUALIFIED}, [S.QUALIFIED]
    while todo:
        for dst in TRANSITIONS[todo.pop()]:
            if dst not in seen:
                seen.add(dst)
                todo.append(dst)
    assert seen == set(Status)


def test_every_open_status_can_be_closed_by_the_user() -> None:
    for src in Status:
        if src is not S.CLOSED:
            assert allowed(src, S.CLOSED, Actor.USER), src


def test_document_stages_belong_to_the_builder() -> None:
    for dst in (S.DOCUMENTS_GENERATED, S.AWAITING_USER_VALIDATION, S.READY_TO_APPLY):
        for src in Status:
            assert not allowed(src, dst, Actor.USER), (src, dst)


def test_the_builder_never_touches_submitted_or_later() -> None:
    for src in Status:
        if src not in PRE_SUBMISSION:
            builder_moves = [d for d, a in TRANSITIONS[src].items() if Actor.BUILDER in a]
            # Only automation stopping (Phase 7) is a non-user move after documents.
            assert builder_moves == [], (src, builder_moves)
    assert not allowed(S.READY_TO_APPLY, S.SUBMITTED, Actor.BUILDER)


def test_user_moves_exclude_submission() -> None:
    assert S.SUBMITTED not in user_moves(S.READY_TO_APPLY)
    assert user_moves(S.SUBMITTED) == [S.INTERVIEW, S.OFFER_RECEIVED, S.REJECTED, S.CLOSED]
    assert user_moves(S.CLOSED) == []


# --- planning a move ------------------------------------------------------------------------


def test_allowed_move() -> None:
    a = app(S.SUBMITTED)
    move = plan_move(a, S.INTERVIEW, Actor.USER)
    assert (move.src, move.dst, move.forced) == (S.SUBMITTED, S.INTERVIEW, False)
    apply_move(a, move, T0 + timedelta(days=3), None)
    assert a.status is S.INTERVIEW and a.status_changed_at == T0 + timedelta(days=3)


def test_disallowed_move_needs_force_and_a_reason() -> None:
    a = app(S.REJECTED)
    with pytest.raises(ConflictError) as e:
        plan_move(a, S.INTERVIEW, Actor.USER)
    assert e.value.code == "TRANSITION_NOT_ALLOWED"
    with pytest.raises(ValidationFailedError) as v:
        plan_move(a, S.INTERVIEW, Actor.USER, force=True, reason="  ")
    assert v.value.code == "REASON_REQUIRED"
    move = plan_move(a, S.INTERVIEW, Actor.USER, force=True, reason="They called back")
    assert move.forced and move.reason == "They called back"


def test_the_builder_cannot_force() -> None:
    with pytest.raises(ConflictError):
        plan_move(app(S.SUBMITTED), S.QUALIFIED, Actor.BUILDER, force=True, reason="x" * 10)


def test_closing_needs_a_reason_and_reopening_clears_it() -> None:
    a = app(S.SUBMITTED)
    with pytest.raises(ValidationFailedError) as e:
        plan_move(a, S.CLOSED, Actor.USER)
    assert e.value.code == "CLOSE_REASON_REQUIRED"
    with pytest.raises(ValidationFailedError):
        plan_move(a, S.INTERVIEW, Actor.USER, close_reason=CloseReason.OTHER)
    move = plan_move(a, S.CLOSED, Actor.USER, close_reason=CloseReason.NO_RESPONSE)
    apply_move(a, move, T0, CloseReason.NO_RESPONSE)
    assert a.close_reason is CloseReason.NO_RESPONSE
    reopen = plan_move(a, S.SUBMITTED, Actor.USER, force=True, reason="They replied after all")
    apply_move(a, reopen, T0, None)
    assert a.status is S.SUBMITTED and a.close_reason is None


def test_same_status_is_a_conflict() -> None:
    with pytest.raises(ConflictError) as e:
        plan_move(app(S.INTERVIEW), S.INTERVIEW, Actor.USER)
    assert e.value.code == "SAME_STATUS"


# --- following the draft --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "draft", "path"),
    [
        (S.QUALIFIED, "building", [S.DOCUMENTS_GENERATED]),
        (S.DOCUMENTS_GENERATED, "review", [S.AWAITING_USER_VALIDATION]),
        (S.QUALIFIED, "review", [S.DOCUMENTS_GENERATED, S.AWAITING_USER_VALIDATION]),
        (
            S.QUALIFIED,
            "approved",
            [S.DOCUMENTS_GENERATED, S.AWAITING_USER_VALIDATION, S.READY_TO_APPLY],
        ),
        (S.AWAITING_USER_VALIDATION, "approved", [S.READY_TO_APPLY]),
        (S.READY_TO_APPLY, "review", [S.AWAITING_USER_VALIDATION]),  # reopened
        (S.READY_TO_APPLY, "discarded", [S.QUALIFIED]),
        (S.AWAITING_USER_VALIDATION, "discarded", [S.QUALIFIED]),
        (S.DOCUMENTS_GENERATED, "failed", [S.QUALIFIED]),
        (S.AWAITING_USER_VALIDATION, "building", []),  # replacing a draft keeps the stage
        (S.AWAITING_USER_VALIDATION, "review", []),  # already there
        (S.QUALIFIED, "discarded", []),
        (S.QUALIFIED, "unknown", []),
    ],
)
def test_draft_path(current: Status, draft: str, path: list[Status]) -> None:
    assert draft_path(current, draft) == path
    node = current
    for step in path:  # every step is a builder move in the table
        assert allowed(node, step, Actor.BUILDER), (node, step)
        node = step


@pytest.mark.parametrize("current", [s for s in Status if s not in PRE_SUBMISSION])
@pytest.mark.parametrize("draft", ["building", "review", "approved", "discarded", "failed"])
def test_draft_never_moves_a_submitted_application(current: Status, draft: str) -> None:
    assert draft_path(current, draft) == []


# --- apply method ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "sources", "method"),
    [
        ("https://boards.greenhouse.io/acme/jobs/1", ("url",), ApplyMethod.GREENHOUSE),
        ("https://job-boards.eu.greenhouse.io/acme/jobs/1", (), ApplyMethod.GREENHOUSE),
        ("https://jobs.lever.co/acme/abc/apply", (), ApplyMethod.LEVER),
        ("https://jobs.ashbyhq.com/acme/123", (), ApplyMethod.ASHBY),
        ("mailto:jobs@acme.example", (), ApplyMethod.EMAIL),
        ("https://careers.acme.example/apply", ("greenhouse",), ApplyMethod.EXTERNAL_FORM),
        ("https://evilgreenhouse.io/x", (), ApplyMethod.EXTERNAL_FORM),  # not a subdomain
        ("https://greenhouse.io.evil.example/x", (), ApplyMethod.EXTERNAL_FORM),
        (None, ("lever",), ApplyMethod.LEVER),
        (None, ("paste",), ApplyMethod.UNKNOWN),
        ("javascript:alert(1)", (), ApplyMethod.UNKNOWN),
        ("javascript:alert(1)", ("ashby",), ApplyMethod.ASHBY),
    ],
)
def test_detect_method(url: str | None, sources: tuple[str, ...], method: ApplyMethod) -> None:
    guess = detect_method(url, sources)
    assert guess.method is method, guess
    assert guess.reason
    assert guess.url is None or guess.url.startswith(("https://", "http://", "mailto:"))


# --- answers and checklist ------------------------------------------------------------------


def test_answers_come_only_from_the_profile() -> None:
    profile = {
        "first_name": "Dana",
        "last_name": "Martin",
        "email_public": "dana@example.com",
        "city": "Paris",
        "country": "FR",
        "work_authorized_countries": ["FR", "DE"],
        "willing_to_relocate": False,
    }
    prefs = {"salary_min": 55000, "salary_currency": "EUR", "salary_period": "year"}
    answers = {a.key: a for a in prepared_answers(profile, prefs, ["French (native)"])}
    assert answers["full_name"].value == "Dana Martin"
    assert answers["location"].value == "Paris, FR"
    assert answers["work_authorization"].value == "FR, DE"
    assert answers["relocation"].value == "No"
    assert answers["salary"].value == "55,000 EUR per year"
    assert answers["languages"].value == "French (native)"
    # Not set: reported as missing, never guessed.
    assert answers["phone"].value is None and answers["linkedin"].value is None
    assert all(a.source for a in answers.values())


def test_empty_profile_gives_no_values() -> None:
    answers = prepared_answers({}, {}, [])
    assert all(a.value is None for a in answers)
    items = {
        c.key: c
        for c in checklist(
            documents_approved=False, answers=answers, has_apply_link=False, submitted=False
        )
    }
    assert not items["profile"].done and "phone" in items["profile"].label
    assert not any(c.done for c in items.values())


# --- statistics -----------------------------------------------------------------------------


def ev(app_id: UUID, to: Status, day: float, src: Status | None = None) -> Event:
    return Event(
        uuid4(), uuid4(), app_id, src, to, Actor.USER, False, None, T0 + timedelta(days=day)
    )


def test_stats_from_events() -> None:
    a, b, c, d = uuid4(), uuid4(), uuid4(), uuid4()
    events = [
        # a: qualified -> submitted (own documents) -> interview -> offer
        ev(a, S.QUALIFIED, 0),
        ev(a, S.SUBMITTED, 2),
        ev(a, S.INTERVIEW, 12),
        ev(a, S.OFFER_RECEIVED, 20),
        # b: documents -> ready -> submitted -> rejected -> closed
        ev(b, S.QUALIFIED, 0),
        ev(b, S.DOCUMENTS_GENERATED, 0),
        ev(b, S.AWAITING_USER_VALIDATION, 0),
        ev(b, S.READY_TO_APPLY, 1),
        ev(b, S.SUBMITTED, 4),
        ev(b, S.REJECTED, 10),
        ev(b, S.CLOSED, 11),
        # c: submitted, no answer yet
        ev(c, S.QUALIFIED, 0),
        ev(c, S.SUBMITTED, 6),
        # d: dropped before applying
        ev(d, S.QUALIFIED, 0),
        ev(d, S.CLOSED, 1),
    ]
    stats = compute([S.OFFER_RECEIVED, S.CLOSED, S.SUBMITTED, S.CLOSED], events)
    assert stats.total == 4 and stats.open == 2
    funnel = dict(stats.funnel)
    assert [s for s, _ in stats.funnel] == list(FUNNEL)
    assert funnel[S.QUALIFIED] == 4
    assert funnel[S.READY_TO_APPLY] == 3  # a went straight to submitted: still counted
    assert funnel[S.SUBMITTED] == 3
    assert funnel[S.INTERVIEW] == 1 and funnel[S.OFFER_RECEIVED] == 1
    assert (stats.submitted, stats.responded, stats.response_rate) == (3, 2, 0.667)
    times = {t.status: t for t in stats.time_in_stage}
    assert times[S.SUBMITTED].samples == 2  # a and b left it; c is still there
    assert times[S.SUBMITTED].median_days == 8.0  # a: 10 days, b: 6 days


def test_stats_with_nothing_submitted() -> None:
    stats = compute([], [])
    assert stats.response_rate is None and stats.total == 0
    assert all(n == 0 for _, n in stats.funnel)


def test_a_forced_interview_counts_as_submitted() -> None:
    a = uuid4()
    stats = compute([S.INTERVIEW], [ev(a, S.QUALIFIED, 0), ev(a, S.INTERVIEW, 3)])
    assert stats.submitted == 1 and stats.responded == 1
