"""Results of quality/compliance gates (the gates themselves arrive with later phases)."""

from dataclasses import dataclass, field
from enum import StrEnum


class Severity(StrEnum):
    WARN = "warn"
    BLOCK = "block"


@dataclass(frozen=True, slots=True)
class Violation:
    code: str
    severity: Severity
    detail: str = ""


@dataclass(frozen=True, slots=True)
class GateResult:
    gate: str
    violations: tuple[Violation, ...] = field(default_factory=tuple)

    @property
    def passed(self) -> bool:
        return all(v.severity is not Severity.BLOCK for v in self.violations)
