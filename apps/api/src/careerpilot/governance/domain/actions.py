"""Registry of external/side-effecting actions and their permission levels.

The registry is code, not data: adding an action is a reviewed change. Users only choose a
mode per action within the limits declared here.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum


class PermissionLevel(IntEnum):
    READ = 1
    DRAFT = 2
    WRITE = 3
    SEND = 4


class PolicyMode(StrEnum):
    DENY = "deny"
    ASK_EACH_TIME = "ask_each_time"
    ALLOW = "allow"


@dataclass(frozen=True, slots=True)
class ActionSpec:
    name: str
    level: PermissionLevel
    description: str
    implemented: bool
    default_mode: PolicyMode
    user_can_allow: bool
    required_integration: str | None = None

    def __post_init__(self) -> None:
        # Invariant from the security spec: send-level actions always need a per-action approval.
        if self.level is PermissionLevel.SEND and self.user_can_allow:
            raise ValueError(f"{self.name}: send-level actions cannot be user-allowable")
        if self.default_mode is PolicyMode.ALLOW and not self.user_can_allow:
            raise ValueError(f"{self.name}: default ALLOW requires user_can_allow")


def _registry(*specs: ActionSpec) -> Mapping[str, ActionSpec]:
    names = [s.name for s in specs]
    if len(names) != len(set(names)):
        raise ValueError("duplicate action names in registry")
    return {s.name: s for s in specs}


ACTIONS: Mapping[str, ActionSpec] = _registry(
    ActionSpec(
        "job_source.read",
        PermissionLevel.READ,
        "Search configured job sources",
        implemented=False,
        default_mode=PolicyMode.ALLOW,
        user_can_allow=True,
    ),
    ActionSpec(
        "document.generate",
        PermissionLevel.WRITE,
        "Generate tailored CVs and letters",
        implemented=False,
        default_mode=PolicyMode.ALLOW,
        user_can_allow=True,
    ),
    ActionSpec(
        "email.create_draft",
        PermissionLevel.DRAFT,
        "Create email drafts in your mailbox",
        implemented=False,
        default_mode=PolicyMode.ALLOW,
        user_can_allow=True,
        required_integration="gmail",
    ),
    ActionSpec(
        "email.send",
        PermissionLevel.SEND,
        "Send an email on your behalf",
        implemented=False,
        default_mode=PolicyMode.ASK_EACH_TIME,
        user_can_allow=False,
        required_integration="gmail",
    ),
    ActionSpec(
        "application.submit",
        PermissionLevel.SEND,
        "Submit a job application form",
        implemented=False,
        default_mode=PolicyMode.ASK_EACH_TIME,
        user_can_allow=False,
    ),
    ActionSpec(
        "people.search",
        PermissionLevel.READ,
        "Search public sources for company contacts",
        implemented=False,
        default_mode=PolicyMode.ASK_EACH_TIME,
        user_can_allow=True,
    ),
    ActionSpec(
        "demo.echo",
        PermissionLevel.SEND,
        "Demo: rehearse an approval (nothing leaves CareerPilot)",
        implemented=True,
        default_mode=PolicyMode.ASK_EACH_TIME,
        user_can_allow=False,
    ),
    ActionSpec(
        "linkedin.automation",
        PermissionLevel.SEND,
        "Automated LinkedIn actions (never offered)",
        implemented=False,
        default_mode=PolicyMode.DENY,
        user_can_allow=False,
    ),
)
