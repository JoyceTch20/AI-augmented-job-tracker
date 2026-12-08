"""What a CV and a letter say, as data. Rendering only ever reads these models (ADR-0004).

Every line carries its sources: the confirmed facts, profile fields or posting fields it comes
from. Fields copied from a fact (company, title, dates...) must stay equal to the fact; the
truth gate checks it (validation.py).
"""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from careerpilot.shared.hashing import payload_sha256

SCHEMA_VERSION = 1

Language = Literal["en", "fr"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
YearMonth = Annotated[str, StringConstraints(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


class Template(StrEnum):
    CLASSIC = "classic"
    MODERN = "modern"
    COMPACT = "compact"


TEMPLATE_LABELS = {
    Template.CLASSIC: "Classic: one column, serif",
    Template.MODERN: "Modern: sans-serif with a coloured accent",
    Template.COMPACT: "Compact: dense, fits more on one page",
}


class EvidenceKind(StrEnum):
    FACT = "fact"  # ref: the fact id
    PROFILE = "profile"  # ref: a profile field (summary, headline)
    POSTING = "posting"  # ref: a posting field (title, company): says nothing about the user


class LineKind(StrEnum):
    CLAIM = "claim"  # says something about the user: needs sources
    COURTESY = "courtesy"  # a fixed letter formula (greeting, closing, "I am applying for...")


class LineOrigin(StrEnum):
    GENERATED = "generated"  # written by CareerPilot
    EDITED = "edited"  # written or changed by the user


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRef(_Model):
    kind: EvidenceKind
    ref: Annotated[str, StringConstraints(min_length=1, max_length=64)]


class Line(_Model):
    text: Text
    sources: Annotated[list[SourceRef], Field(max_length=10)] = []
    kind: LineKind = LineKind.CLAIM
    origin: LineOrigin = LineOrigin.GENERATED


Lines = Annotated[list[Line], Field(max_length=15)]


class CvIdentity(_Model):
    name: ShortText
    headline: ShortText | None = None
    email: ShortText | None = None
    phone: ShortText | None = None
    location: ShortText | None = None
    links: Annotated[list[ShortText], Field(max_length=4)] = []


class CvExperience(_Model):
    fact_id: UUID
    company: ShortText
    title: ShortText
    location: ShortText | None = None
    start_ym: YearMonth | None = None
    end_ym: YearMonth | None = None
    bullets: Lines = []


class CvEducation(_Model):
    fact_id: UUID
    institution: ShortText
    degree: ShortText | None = None
    field: ShortText | None = None
    start_ym: YearMonth | None = None
    end_ym: YearMonth | None = None
    grade: ShortText | None = None


class CvProject(_Model):
    fact_id: UUID
    name: ShortText
    url: ShortText | None = None
    bullets: Lines = []


class CvSkill(_Model):
    fact_id: UUID
    name: ShortText


class CvSkillGroup(_Model):
    label: ShortText
    skills: Annotated[list[CvSkill], Field(max_length=40)]


class CvLanguage(_Model):
    fact_id: UUID
    language: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")]
    level: ShortText | None = None


class CvCertification(_Model):
    fact_id: UUID
    name: ShortText
    issuer: ShortText | None = None
    issued_ym: YearMonth | None = None


class CvContent(_Model):
    schema_version: Literal[1] = 1
    language: Language = "en"
    template: Template = Template.CLASSIC
    max_pages: Literal[1, 2] = 1
    identity: CvIdentity
    summary: Line | None = None
    experiences: Annotated[list[CvExperience], Field(max_length=15)] = []
    education: Annotated[list[CvEducation], Field(max_length=8)] = []
    projects: Annotated[list[CvProject], Field(max_length=8)] = []
    skills: Annotated[list[CvSkillGroup], Field(max_length=4)] = []
    languages: Annotated[list[CvLanguage], Field(max_length=8)] = []
    certifications: Annotated[list[CvCertification], Field(max_length=8)] = []

    def sha256(self) -> str:
        return payload_sha256(self.model_dump(mode="json"))


class LetterContent(_Model):
    schema_version: Literal[1] = 1
    language: Language = "en"
    sender: CvIdentity
    company: ShortText
    job_title: ShortText
    date: ShortText
    greeting: Line
    paragraphs: Annotated[list[Lines], Field(min_length=1, max_length=6)]
    closing: Line
    signature: ShortText

    def sha256(self) -> str:
        return payload_sha256(self.model_dump(mode="json"))


def fact_ref(fact_id: UUID) -> SourceRef:
    return SourceRef(kind=EvidenceKind.FACT, ref=str(fact_id))


def lines_of(content: CvContent | LetterContent) -> list[tuple[str, Line]]:
    """Every line with its path, for validation and display ("experiences[0].bullets[1]")."""
    out: list[tuple[str, Line]] = []
    if isinstance(content, CvContent):
        if content.summary:
            out.append(("summary", content.summary))
        for i, exp in enumerate(content.experiences):
            out += [(f"experiences[{i}].bullets[{j}]", b) for j, b in enumerate(exp.bullets)]
        for i, proj in enumerate(content.projects):
            out += [(f"projects[{i}].bullets[{j}]", b) for j, b in enumerate(proj.bullets)]
    else:
        out.append(("greeting", content.greeting))
        for i, para in enumerate(content.paragraphs):
            out += [(f"paragraphs[{i}][{j}]", line) for j, line in enumerate(para)]
        out.append(("closing", content.closing))
    return out
