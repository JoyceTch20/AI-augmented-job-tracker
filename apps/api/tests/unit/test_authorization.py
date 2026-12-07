"""Exhaustive tests of the pure authorization decision."""

import itertools
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from careerpilot.governance.domain.actions import ACTIONS, ActionSpec, PermissionLevel, PolicyMode
from careerpilot.governance.domain.approvals import Approval, ApprovalStatus
from careerpilot.governance.domain.authorization import (
    AuthorizationFacts,
    DecisionKind,
    DenyReason,
    decide,
    effective_mode,
    validate_policy_change,
)
from careerpilot.governance.domain.gates import GateResult, Severity, Violation
from careerpilot.shared.errors import ConflictError, ValidationFailedError
from careerpilot.shared.hashing import payload_sha256


def spec(
    level: PermissionLevel = PermissionLevel.DRAFT,
    *,
    implemented: bool = True,
    default: PolicyMode = PolicyMode.ASK_EACH_TIME,
    can_allow: bool = True,
    integration: str | None = None,
) -> ActionSpec:
    return ActionSpec("test.action", level, "t", implemented, default, can_allow, integration)


OK = AuthorizationFacts(integration_connected=True, caps_ok=True, gates_passed=True)
BOOLS = (True, False)
MODES = (None, *PolicyMode)


def test_unknown_action_denied() -> None:
    assert decide(None, PolicyMode.ALLOW, OK).reason is DenyReason.UNKNOWN_ACTION


def test_not_implemented_denied_even_if_allowed() -> None:
    d = decide(spec(implemented=False, default=PolicyMode.ALLOW), PolicyMode.ALLOW, OK)
    assert d.reason is DenyReason.NOT_IMPLEMENTED


@pytest.mark.parametrize(
    ("connected", "caps", "gates", "user_mode"),
    list(itertools.product(BOOLS, BOOLS, BOOLS, MODES)),
)
def test_decision_matrix_for_send_level(
    connected: bool, caps: bool, gates: bool, user_mode: PolicyMode | None
) -> None:
    """Send-level actions are NEVER allowed without approval, whatever the inputs."""
    s = spec(PermissionLevel.SEND, can_allow=False, integration="gmail")
    d = decide(s, user_mode, AuthorizationFacts(connected, caps, gates))
    assert d.kind is not DecisionKind.ALLOW
    if not connected:
        assert d.reason is DenyReason.INTEGRATION_REQUIRED
    elif user_mode is PolicyMode.DENY:
        assert d.reason is DenyReason.POLICY_DENY
    elif not caps:
        assert d.reason is DenyReason.CAP_EXCEEDED
    elif not gates:
        assert d.reason is DenyReason.GATE_FAILED
    else:
        assert d.kind is DecisionKind.REQUIRE_APPROVAL


@pytest.mark.parametrize(
    ("user_mode", "expected"),
    [
        (PolicyMode.ALLOW, DecisionKind.ALLOW),
        (PolicyMode.ASK_EACH_TIME, DecisionKind.REQUIRE_APPROVAL),
        (PolicyMode.DENY, DecisionKind.DENY),
        (None, DecisionKind.REQUIRE_APPROVAL),  # falls back to the spec default
    ],
)
def test_user_mode_for_allowable_action(
    user_mode: PolicyMode | None, expected: DecisionKind
) -> None:
    assert decide(spec(), user_mode, OK).kind is expected


def test_gates_and_caps_checked_before_asking() -> None:
    assert (
        decide(spec(), None, AuthorizationFacts(True, True, False)).reason is DenyReason.GATE_FAILED
    )
    assert (
        decide(spec(), None, AuthorizationFacts(True, False, True)).reason
        is DenyReason.CAP_EXCEEDED
    )


def test_effective_mode_degrades_allow_on_non_allowable() -> None:
    s = spec(PermissionLevel.SEND, can_allow=False)
    assert effective_mode(s, PolicyMode.ALLOW) is PolicyMode.ASK_EACH_TIME


def test_registry_invariants() -> None:
    for s in ACTIONS.values():
        if s.level is PermissionLevel.SEND:
            assert not s.user_can_allow, s.name
    assert ACTIONS["linkedin.automation"].default_mode is PolicyMode.DENY
    with pytest.raises(ValueError):
        ActionSpec("bad", PermissionLevel.SEND, "", True, PolicyMode.ASK_EACH_TIME, True)


def test_policy_change_validation() -> None:
    with pytest.raises(ValidationFailedError):
        validate_policy_change(ACTIONS["email.send"], PolicyMode.ALLOW)
    with pytest.raises(ValidationFailedError):
        validate_policy_change(None, PolicyMode.DENY)
    validate_policy_change(ACTIONS["email.send"], PolicyMode.DENY)


def test_gate_result_passes_on_warnings_only() -> None:
    assert GateResult("g", (Violation("W", Severity.WARN),)).passed
    assert not GateResult("g", (Violation("B", Severity.BLOCK),)).passed


def _approval(**kw: object) -> Approval:
    now = datetime(2026, 12, 7, tzinfo=UTC)
    payload = {"to": "jobs@example.com"}
    base: dict[str, object] = dict(
        id=uuid4(),
        user_id=uuid4(),
        action="email.send",
        payload=payload,
        payload_sha256=payload_sha256(payload),
        preview={},
        status=ApprovalStatus.PENDING,
        created_at=now,
        expires_at=now + timedelta(hours=24),
    )
    base.update(kw)
    return Approval(**base)  # type: ignore[arg-type]


def test_approval_decidable_rules() -> None:
    a = _approval()
    now = a.created_at
    a.ensure_decidable(now, a.payload_sha256)
    with pytest.raises(ConflictError, match="changed"):
        a.ensure_decidable(now, "0" * 64)
    with pytest.raises(ConflictError, match="expired"):
        a.ensure_decidable(a.expires_at, a.payload_sha256)
    with pytest.raises(ConflictError, match="already"):
        _approval(status=ApprovalStatus.APPROVED).ensure_decidable(now, a.payload_sha256)
    assert a.display_status(a.expires_at) == "expired"


def test_payload_tamper_detection() -> None:
    a = _approval()
    assert a.payload_intact()
    a.payload["to"] = "attacker@example.com"
    assert not a.payload_intact()
