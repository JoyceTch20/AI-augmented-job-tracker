"""Pure, deterministic authorization decision. No I/O: exhaustively unit-tested."""

from dataclasses import dataclass
from enum import StrEnum

from careerpilot.governance.domain.actions import ActionSpec, PolicyMode
from careerpilot.shared.errors import ValidationFailedError


class DecisionKind(StrEnum):
    ALLOW = "allow"
    REQUIRE_APPROVAL = "require_approval"
    DENY = "deny"


class DenyReason(StrEnum):
    UNKNOWN_ACTION = "UNKNOWN_ACTION"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"
    INTEGRATION_REQUIRED = "INTEGRATION_REQUIRED"
    POLICY_DENY = "POLICY_DENY"
    CAP_EXCEEDED = "CAP_EXCEEDED"
    GATE_FAILED = "GATE_FAILED"


@dataclass(frozen=True, slots=True)
class Decision:
    kind: DecisionKind
    reason: DenyReason | None = None

    @staticmethod
    def deny(reason: DenyReason) -> "Decision":
        return Decision(DecisionKind.DENY, reason)


@dataclass(frozen=True, slots=True)
class AuthorizationFacts:
    integration_connected: bool
    caps_ok: bool
    gates_passed: bool


def effective_mode(spec: ActionSpec, user_mode: PolicyMode | None) -> PolicyMode:
    """The user's mode, else the default. ALLOW on a non-allowable action degrades to ASK."""
    mode = user_mode if user_mode is not None else spec.default_mode
    if mode is PolicyMode.ALLOW and not spec.user_can_allow:
        return PolicyMode.ASK_EACH_TIME
    return mode


def decide(
    spec: ActionSpec | None, user_mode: PolicyMode | None, facts: AuthorizationFacts
) -> Decision:
    """Order matters: hard constraints first, then the user's policy.

    Caps and gates are checked before asking for approval too, so the user is never asked to
    approve something that would be refused anyway.
    """
    if spec is None:
        return Decision.deny(DenyReason.UNKNOWN_ACTION)
    if not spec.implemented:
        return Decision.deny(DenyReason.NOT_IMPLEMENTED)
    if spec.required_integration is not None and not facts.integration_connected:
        return Decision.deny(DenyReason.INTEGRATION_REQUIRED)
    mode = effective_mode(spec, user_mode)
    if mode is PolicyMode.DENY:
        return Decision.deny(DenyReason.POLICY_DENY)
    if not facts.caps_ok:
        return Decision.deny(DenyReason.CAP_EXCEEDED)
    if not facts.gates_passed:
        return Decision.deny(DenyReason.GATE_FAILED)
    if mode is PolicyMode.ASK_EACH_TIME:
        return Decision(DecisionKind.REQUIRE_APPROVAL)
    return Decision(DecisionKind.ALLOW)


def validate_policy_change(spec: ActionSpec | None, mode: PolicyMode) -> ActionSpec:
    if spec is None:
        raise ValidationFailedError("Unknown action", code="UNKNOWN_ACTION")
    if mode is PolicyMode.ALLOW and not spec.user_can_allow:
        raise ValidationFailedError(
            f"'{spec.name}' always requires a per-action approval", code="MODE_NOT_ALLOWED"
        )
    return spec
