"""Professional facts (Professional Knowledge Memory) and the provenance rules around them.

Every fact records where it came from. The rule that protects the user: an agent can never
change a fact the user entered or validated; it can only propose a suggestion (see
`suggestions.py`). Facts are only ever created from validated field schemas below.
"""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from careerpilot.shared.errors import PermissionDeniedError, ValidationFailedError


class Provenance(StrEnum):
    USER_PROVIDED = "user_provided"  # typed by the user
    DOCUMENT_EXTRACTED = "document_extracted"  # read from one of the user's documents
    AI_INFERRED = "ai_inferred"  # deduced by a model, not literally present in a source
    USER_VALIDATED = "user_validated"  # came from a document or a model, then confirmed


PROTECTED = frozenset({Provenance.USER_PROVIDED, Provenance.USER_VALIDATED})
MACHINE = frozenset({Provenance.DOCUMENT_EXTRACTED, Provenance.AI_INFERRED})


class FactKind(StrEnum):
    EXPERIENCE = "experience"
    ACHIEVEMENT = "achievement"
    EDUCATION = "education"
    PROJECT = "project"
    SKILL = "skill"
    CERTIFICATION = "certification"
    LANGUAGE = "language"


# --- Field schemas -------------------------------------------------------------------------

YearMonth = Annotated[str, StringConstraints(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
WebUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^https?://[^\s]+$")
]


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    FREELANCE = "freelance"
    INTERNSHIP = "internship"
    APPRENTICESHIP = "apprenticeship"
    OTHER = "other"


class ProjectContext(StrEnum):
    ACADEMIC = "academic"
    PERSONAL = "personal"
    PROFESSIONAL = "professional"


class LanguageLevel(StrEnum):
    A1 = "A1"
    A2 = "A2"
    B1 = "B1"
    B2 = "B2"
    C1 = "C1"
    C2 = "C2"
    NATIVE = "native"


class FactFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    def parent_id(self) -> UUID | None:
        return None


def _ordered(start: str | None, end: str | None, what: str) -> None:
    if start and end and end < start:  # "YYYY-MM" strings sort chronologically
        raise ValueError(f"{what} cannot be before the start")


class ExperienceFields(FactFields):
    company: Name
    title: Name
    employment_type: EmploymentType | None = None
    location: Short | None = None
    start_ym: YearMonth | None = None
    end_ym: YearMonth | None = None  # None: ongoing (or unknown)
    description: Long | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _ordered(self.start_ym, self.end_ym, "The end date")
        return self


class AchievementFields(FactFields):
    experience_id: UUID
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]

    def parent_id(self) -> UUID | None:
        return self.experience_id


class EducationFields(FactFields):
    institution: Name
    degree: Short | None = None
    field: Short | None = None
    start_ym: YearMonth | None = None
    end_ym: YearMonth | None = None
    grade: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _ordered(self.start_ym, self.end_ym, "The end date")
        return self


class ProjectFields(FactFields):
    name: Name
    context: ProjectContext | None = None
    description: Long | None = None
    url: WebUrl | None = None
    start_ym: YearMonth | None = None
    end_ym: YearMonth | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _ordered(self.start_ym, self.end_ym, "The end date")
        return self


class SkillFields(FactFields):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    proficiency: Annotated[int, Field(ge=1, le=5)] | None = None
    years: Annotated[int, Field(ge=0, le=60)] | None = None
    last_used_ym: YearMonth | None = None


class CertificationFields(FactFields):
    name: Name
    issuer: Short | None = None
    issued_ym: YearMonth | None = None
    expires_ym: YearMonth | None = None
    credential_url: WebUrl | None = None
    document_id: UUID | None = None

    @model_validator(mode="after")
    def _dates(self) -> Self:
        _ordered(self.issued_ym, self.expires_ym, "The expiry date")
        return self


class LanguageFields(FactFields):
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")]  # ISO 639-1
    level: LanguageLevel | None = None


FIELDS: dict[FactKind, type[FactFields]] = {
    FactKind.EXPERIENCE: ExperienceFields,
    FactKind.ACHIEVEMENT: AchievementFields,
    FactKind.EDUCATION: EducationFields,
    FactKind.PROJECT: ProjectFields,
    FactKind.SKILL: SkillFields,
    FactKind.CERTIFICATION: CertificationFields,
    FactKind.LANGUAGE: LanguageFields,
}


def parse_fields(kind: FactKind, data: dict[str, Any]) -> FactFields:
    """Validate raw data against the kind's schema (ValidationFailedError with details)."""
    try:
        return FIELDS[kind].model_validate(data)
    except ValidationError as exc:
        errors = [
            {"loc": [str(p) for p in e["loc"]], "msg": e["msg"], "type": e["type"]}
            for e in exc.errors()
        ]
        problems = "; ".join(f"{'.'.join(e['loc']) or 'data'}: {e['msg']}" for e in errors)
        raise ValidationFailedError(
            f"Invalid {kind}: {problems}", code="FACT_INVALID", errors=errors
        ) from exc


# --- Facts and provenance --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Origin:
    provenance: Provenance
    source_document_id: UUID | None = None
    source_span: dict[str, Any] | None = None  # e.g. {"quote": "...", "page": 1}
    confidence: float | None = None  # for extracted/inferred facts, 0..1
    validated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValidationFailedError("Confidence must be between 0 and 1")
        if self.provenance in MACHINE and self.validated_at is not None:
            raise ValidationFailedError("Machine-made facts are not validated")


USER_ORIGIN = Origin(Provenance.USER_PROVIDED)


@dataclass(frozen=True, slots=True)
class Fact:
    id: UUID
    user_id: UUID
    kind: FactKind
    fields: FactFields
    origin: Origin
    created_at: datetime
    updated_at: datetime

    def snapshot(self) -> dict[str, Any]:
        """JSON-safe state, as stored in the edit history."""
        return {
            "kind": self.kind.value,
            "data": self.fields.model_dump(mode="json"),
            "provenance": self.origin.provenance.value,
            "source_document_id": (
                str(self.origin.source_document_id) if self.origin.source_document_id else None
            ),
            "confidence": self.origin.confidence,
        }


def edited_by_user(origin: Origin, now: datetime) -> Origin:
    """A user editing a machine-made fact has reviewed it: it becomes user_validated."""
    if origin.provenance is Provenance.USER_PROVIDED:
        return origin
    return replace(origin, provenance=Provenance.USER_VALIDATED, validated_at=now)


def validated_by_user(origin: Origin, now: datetime) -> Origin:
    if origin.provenance in PROTECTED:
        return origin  # idempotent: already the user's own
    return replace(origin, provenance=Provenance.USER_VALIDATED, validated_at=now)


def ensure_agent_may_modify(fact: Fact) -> None:
    """Agents may only touch facts that are still machine-made."""
    if fact.origin.provenance in PROTECTED:
        raise PermissionDeniedError(
            "This fact belongs to the user; propose a suggestion instead", code="FACT_PROTECTED"
        )


_ACTOR = re.compile(r"^(user|system|agent:[a-z][a-z0-9_]{0,40})$")


def ensure_actor(actor: str) -> str:
    if not _ACTOR.fullmatch(actor):
        raise ValueError(f"invalid actor: {actor!r}")
    return actor


def is_agent(actor: str) -> bool:
    return actor.startswith("agent:")
