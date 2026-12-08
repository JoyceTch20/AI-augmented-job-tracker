"""The truth gate: does every statement in a CV or letter come from the user's confirmed facts?

Deterministic checks, run on every version before it can be approved:
- every line about the user has sources, and each source is a confirmed fact (or a profile
  field the user typed);
- fields copied from a fact (company, title, dates, degree, skill name...) equal the fact;
- what a line claims is found in its sources: skill names, numbers, and "inflation" words
  (senior, lead, PhD, award...) that change what the facts say.

A problem in text CareerPilot wrote is an error and blocks approval. The same problem in text
the user wrote is a warning: the user may know something their facts do not say yet, but they
must acknowledge it before approving.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal
from uuid import UUID

from careerpilot.builder.domain.content import (
    CvContent,
    CvIdentity,
    EvidenceKind,
    LetterContent,
    Line,
    LineKind,
    LineOrigin,
    lines_of,
)
from careerpilot.builder.domain.selection import Posting, courtesy_texts
from careerpilot.knowledge.domain.facts import PROTECTED, Fact, FactKind, SkillFields
from careerpilot.knowledge.domain.profile import ProfileFields
from careerpilot.matching.domain.skills import canonical, find_skills, fold, with_implied

Severity = Literal["error", "warning"]


class IssueCode(StrEnum):
    NO_SOURCE = "no_source"
    SOURCE_UNKNOWN = "source_unknown"
    SOURCE_UNCONFIRMED = "source_unconfirmed"
    SOURCE_WRONG_KIND = "source_wrong_kind"
    FIELD_CHANGED = "field_changed"
    UNSUPPORTED_SKILL = "unsupported_skill"
    UNSUPPORTED_NUMBER = "unsupported_number"
    UNSUPPORTED_TERM = "unsupported_term"
    COURTESY_CHANGED = "courtesy_changed"
    NAME_MISSING = "name_missing"
    EMPTY = "empty"
    # Found in the compiled PDF.
    TOO_LONG = "too_long"
    MISSING_FROM_PDF = "missing_from_pdf"
    MISSING_GLYPHS = "missing_glyphs"


@dataclass(frozen=True, slots=True)
class Issue:
    code: IssueCode
    severity: Severity
    path: str
    message: str

    def to_json(self) -> dict[str, str]:
        return {
            "code": self.code.value,
            "severity": self.severity,
            "path": self.path,
            "message": self.message,
        }


@dataclass(slots=True)
class ValidationReport:
    issues: list[Issue] = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")

    def to_json(self) -> dict[str, object]:
        return {
            "errors": self.errors,
            "warnings": self.warnings,
            "issues": [i.to_json() for i in self.issues],
        }


UNCONFIRMED = "This comes from a fact you have not confirmed. Confirm it in your background first."

# Words that change what a fact says about seniority, degrees or recognition. Matched on
# folded text (no accents), as whole words.
SENSITIVE_TERMS = frozenset(
    [
        "senior",
        "junior",
        "lead",
        "principal",
        "staff",
        "head",
        "chief",
        "director",
        "directeur",
        "directrice",
        "manager",
        "vp",
        "cto",
        "ceo",
        "cfo",
        "coo",
        "founder",
        "cofounder",
        "fondateur",
        "fondatrice",
        "architect",
        "architecte",
        "expert",
        "phd",
        "doctorate",
        "doctorat",
        "docteur",
        "master",
        "mba",
        "bachelor",
        "licence",
        "diplome",
        "graduated",
        "award",
        "awarded",
        "prix",
        "laureat",
        "patent",
        "brevet",
        "published",
        "publie",
        "certified",
        "certifie",
    ]
)

_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
# Numbers written as words count too ("eight years"). "One"/"un"/"une" are left out: they are
# mostly articles ("one result", "un poste").
_NUMBER_WORDS = {
    word: str(value)
    for words, start in (
        (
            "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
            "sixteen seventeen eighteen nineteen twenty",
            2,
        ),
        (
            "deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize "
            "dix-sept dix-huit dix-neuf vingt",
            2,
        ),
    )
    for value, word in enumerate(words.split(), start=start)
} | {
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "trente": "30",
    "quarante": "40",
    "cinquante": "50",
    "dozen": "12",
    "douzaine": "12",
}
_WORD = re.compile(r"[a-z0-9]+")


def numbers(text: str) -> set[str]:
    # "1 500" and "1,500" both read as 1500; "2,5" as 2.5.
    squeezed = re.sub("(?<=\\d)[\\s\u00a0\u202f](?=\\d{3}\\b)", "", text)
    out = set()
    for token in _NUMBER.findall(squeezed):
        token = token.replace(",", ".")
        if re.fullmatch(r"\d{1,3}\.\d{3}", token):  # thousands separator
            token = token.replace(".", "")
        out.add(token.lstrip("0") or "0")
    for word in re.findall(r"[a-z]+(?:-[a-z]+)*", fold(text)):
        value = _number_word(word)
        if value is not None:
            out.add(value)
    return out


_UNITS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "un": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "sept": 7,
    "huit": 8, "neuf": 9,
}  # fmt: skip


def _number_word(word: str) -> str | None:
    """ "eight" -> "8"; "twenty-five", "vingt-cinq" and "vingt-et-un" -> "25", "25", "21"."""
    if word in _NUMBER_WORDS:
        return _NUMBER_WORDS[word]
    parts = [p for p in word.split("-") if p != "et"]
    if len(parts) == 2 and parts[0] in _NUMBER_WORDS and parts[1] in _UNITS:
        tens = int(_NUMBER_WORDS[parts[0]])
        if tens % 10 == 0 and tens >= 20:
            return str(tens + _UNITS[parts[1]])
    # Anything else hyphenated: each part on its own ("five-year" -> "5").
    for part in parts:
        if part in _NUMBER_WORDS:
            return _NUMBER_WORDS[part]
    return None


def terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(fold(text)) if w in SENSITIVE_TERMS}


def fact_text(fact: Fact) -> str:
    """The words a fact says. Ids, dates and links are left out: their digits would otherwise
    "support" unrelated numbers (a month 03 backing "3 engineers")."""
    values = fact.fields.model_dump(mode="json", exclude_none=True)
    return " \n".join(
        str(v)
        for k, v in values.items()
        if isinstance(v, str | int | float) and not k.endswith(("_ym", "_id", "url", "proficiency"))
    )


@dataclass(frozen=True, slots=True)
class _Evidence:
    text: str
    skills: set[str]


class _Checker:
    def __init__(
        self,
        facts: Iterable[Fact],
        profile: ProfileFields,
        posting: Posting | None,
    ) -> None:
        self.all = {f.id: f for f in facts}
        self.mine = {i: f for i, f in self.all.items() if f.origin.provenance in PROTECTED}
        self.profile = profile
        self.posting = posting
        self.report = ValidationReport()

    def add(self, code: IssueCode, severity: Severity, path: str, message: str) -> None:
        self.report.issues.append(Issue(code, severity, path, message))

    # ----- sources ---------------------------------------------------------------------------

    def fact(self, path: str, fact_id: UUID, kind: FactKind) -> Fact | None:
        fact = self.mine.get(fact_id)
        if fact is None:
            if fact_id in self.all:
                self.add(
                    IssueCode.SOURCE_UNCONFIRMED,
                    "error",
                    path,
                    UNCONFIRMED,
                )
            else:
                self.add(
                    IssueCode.SOURCE_UNKNOWN,
                    "error",
                    path,
                    "This refers to a fact that does not exist.",
                )
            return None
        if fact.kind is not kind:
            self.add(
                IssueCode.SOURCE_WRONG_KIND,
                "error",
                path,
                f"This should come from a {kind.value} fact.",
            )
            return None
        return fact

    def same(self, path: str, label: str, shown: object, actual: object) -> None:
        if (shown or None) != (actual or None):
            self.add(
                IssueCode.FIELD_CHANGED,
                "error",
                path,
                f"The {label} differs from your fact ({actual or 'empty'}). "
                "Edit the fact in your background instead.",
            )

    def evidence(self, line: Line, path: str, severity: Severity) -> _Evidence | None:
        texts: list[str] = []
        skills: set[str] = set()
        for src in line.sources:
            if src.kind is EvidenceKind.FACT:
                try:
                    fact_id = UUID(src.ref)
                except ValueError:
                    self.add(
                        IssueCode.SOURCE_UNKNOWN,
                        "error",
                        path,
                        "This refers to a fact that does not exist.",
                    )
                    return None
                fact = self.mine.get(fact_id)
                if fact is None:
                    code = (
                        IssueCode.SOURCE_UNCONFIRMED
                        if fact_id in self.all
                        else IssueCode.SOURCE_UNKNOWN
                    )
                    msg = (
                        UNCONFIRMED
                        if code is IssueCode.SOURCE_UNCONFIRMED
                        else "This refers to a fact that does not exist."
                    )
                    self.add(code, "error", path, msg)
                    return None
                texts.append(fact_text(fact))
                if isinstance(fact.fields, SkillFields):
                    name = canonical(fact.fields.name)
                    if name:
                        skills.add(name)
            elif src.kind is EvidenceKind.PROFILE:
                value = (
                    getattr(self.profile, src.ref, None)
                    if src.ref in {"summary", "headline"}
                    else None
                )
                if not value:
                    self.add(
                        IssueCode.SOURCE_UNKNOWN,
                        "error",
                        path,
                        "This refers to an empty profile field.",
                    )
                    return None
                texts.append(str(value))
            elif src.kind is EvidenceKind.POSTING:
                if self.posting is None or src.ref not in {"title", "company"}:
                    self.add(
                        IssueCode.SOURCE_UNKNOWN,
                        "error",
                        path,
                        "This refers to an unknown job field.",
                    )
                    return None
                texts.append(getattr(self.posting, src.ref))
        text = "\n".join(texts)
        return _Evidence(text, with_implied(find_skills(text) | skills))

    # ----- lines -----------------------------------------------------------------------------

    def line(self, path: str, line: Line, courtesy: set[str]) -> None:
        severity: Severity = "error" if line.origin is LineOrigin.GENERATED else "warning"
        if line.kind is LineKind.COURTESY and line.origin is LineOrigin.GENERATED:
            if line.text not in courtesy:
                self.add(
                    IssueCode.COURTESY_CHANGED, "error", path, "This standard sentence was changed."
                )
            return
        if line.kind is LineKind.COURTESY:
            # A formula the user changed: anything it now claims must come from the job's own
            # words (its title, its company) or it is flagged.
            evidence = self.evidence(line, path, severity)
            if evidence is not None:
                self._report(line.text, evidence, path, severity)
            return
        user_sources = [s for s in line.sources if s.kind is not EvidenceKind.POSTING]
        if not user_sources:
            self.add(
                IssueCode.NO_SOURCE,
                severity,
                path,
                "Nothing in your confirmed facts backs this sentence."
                if severity == "error"
                else "You wrote this; it is not linked to any of your confirmed facts.",
            )
            return
        # The job's words say nothing about the user: only the user's own sources back a claim.
        evidence = self.evidence(line.model_copy(update={"sources": user_sources}), path, severity)
        if evidence is not None:
            self._report(line.text, evidence, path, severity)

    def _report(self, text: str, evidence: _Evidence, path: str, severity: Severity) -> None:
        for code, what in self._claims(text, evidence):
            self.add(
                code,
                severity,
                path,
                f"“{what}” is not in the facts this line comes from."
                if severity == "error"
                else f"You wrote “{what}”; it is not in the facts this line comes from.",
            )

    def _claims(self, text: str, evidence: _Evidence) -> list[tuple[IssueCode, str]]:
        out: list[tuple[IssueCode, str]] = []
        for skill in sorted(find_skills(text) - evidence.skills):
            out.append((IssueCode.UNSUPPORTED_SKILL, skill))
        for number in sorted(numbers(text) - numbers(evidence.text)):
            out.append((IssueCode.UNSUPPORTED_NUMBER, number))
        for term in sorted(terms(text) - terms(evidence.text)):
            out.append((IssueCode.UNSUPPORTED_TERM, term))
        return out

    def identity(self, path: str, shown: CvIdentity) -> None:
        p = self.profile
        name = " ".join(x for x in (p.first_name, p.last_name) if x)
        if not name:
            self.add(
                IssueCode.NAME_MISSING,
                "warning",
                path,
                "Add your first and last name to your profile.",
            )
        else:
            self.same(f"{path}.name", "name", shown.name, name)
        self.same(f"{path}.headline", "headline", shown.headline, p.headline)
        self.same(
            f"{path}.email", "email", shown.email, str(p.email_public) if p.email_public else None
        )
        self.same(f"{path}.phone", "phone", shown.phone, p.phone)
        location = ", ".join(x for x in (p.city, p.country) if x) or None
        self.same(f"{path}.location", "location", shown.location, location)
        allowed = {u for u in (p.linkedin_url, p.website_url) if u}
        for i, link in enumerate(shown.links):
            if link not in allowed:
                self.same(f"{path}.links[{i}]", "link", link, None)


def validate_cv(
    content: CvContent, facts: Iterable[Fact], profile: ProfileFields
) -> ValidationReport:
    c = _Checker(facts, profile, None)
    c.identity("identity", content.identity)
    for i, exp in enumerate(content.experiences):
        path = f"experiences[{i}]"
        fact = c.fact(path, exp.fact_id, FactKind.EXPERIENCE)
        if fact:
            f = fact.fields
            for name in ("company", "title", "location", "start_ym", "end_ym"):
                c.same(
                    f"{path}.{name}",
                    name.replace("_ym", "").replace("_", " "),
                    getattr(exp, name),
                    getattr(f, name),
                )
    for i, edu in enumerate(content.education):
        path = f"education[{i}]"
        fact = c.fact(path, edu.fact_id, FactKind.EDUCATION)
        if fact:
            for name in ("institution", "degree", "field", "start_ym", "end_ym", "grade"):
                c.same(
                    f"{path}.{name}",
                    name.replace("_ym", ""),
                    getattr(edu, name),
                    getattr(fact.fields, name),
                )
    for i, proj in enumerate(content.projects):
        path = f"projects[{i}]"
        fact = c.fact(path, proj.fact_id, FactKind.PROJECT)
        if fact:
            c.same(f"{path}.name", "name", proj.name, fact.fields.name)  # type: ignore[attr-defined]
            c.same(f"{path}.url", "link", proj.url, fact.fields.url)  # type: ignore[attr-defined]
    for g, group in enumerate(content.skills):
        for i, skill in enumerate(group.skills):
            path = f"skills[{g}].skills[{i}]"
            fact = c.fact(path, skill.fact_id, FactKind.SKILL)
            if fact:
                c.same(f"{path}.name", "skill", skill.name, fact.fields.name)  # type: ignore[attr-defined]
    for i, lang in enumerate(content.languages):
        path = f"languages[{i}]"
        fact = c.fact(path, lang.fact_id, FactKind.LANGUAGE)
        if fact:
            level = fact.fields.level  # type: ignore[attr-defined]
            c.same(f"{path}.language", "language", lang.language, fact.fields.language)  # type: ignore[attr-defined]
            c.same(f"{path}.level", "level", lang.level, level.value if level else None)
    for i, cert in enumerate(content.certifications):
        path = f"certifications[{i}]"
        fact = c.fact(path, cert.fact_id, FactKind.CERTIFICATION)
        if fact:
            for name in ("name", "issuer", "issued_ym"):
                c.same(
                    f"{path}.{name}",
                    name.replace("_ym", ""),
                    getattr(cert, name),
                    getattr(fact.fields, name),
                )
    for path, line in lines_of(content):
        c.line(path, line, set())
    if not content.experiences and not content.education:
        c.add(IssueCode.EMPTY, "warning", "", "The CV has no experience and no education.")
    return c.report


def validate_letter(
    content: LetterContent, facts: Iterable[Fact], profile: ProfileFields, posting: Posting
) -> ValidationReport:
    c = _Checker(facts, profile, posting)
    c.identity("sender", content.sender)
    c.same("company", "company", content.company, posting.company)
    c.same("job_title", "job title", content.job_title, posting.title)
    courtesy = courtesy_texts(content.language, posting.title, posting.company)
    for path, line in lines_of(content):
        c.line(path, line, courtesy)
    return c.report
