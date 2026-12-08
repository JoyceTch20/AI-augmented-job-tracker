"""The candidate as matching sees them, built only from facts the user stated or confirmed.

Machine-made facts that were never confirmed are left out (the knowledge base guarantees that
accepted suggestions become `user_validated`). Each skill keeps the ids of the facts that show
it, so every "matched" can be traced back to the user's own words.
"""

from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from careerpilot.knowledge.domain.facts import (
    PROTECTED,
    AchievementFields,
    CertificationFields,
    EducationFields,
    EmploymentType,
    ExperienceFields,
    Fact,
    LanguageFields,
    ProjectFields,
    SkillFields,
)
from careerpilot.matching.domain.requirements import degree_level, stems
from careerpilot.matching.domain.skills import BY_NAME, canonical, find_skills

CEFR = ["A1", "A2", "B1", "B2", "C1", "C2"]


def cefr_rank(level: str | None) -> int:
    if level == "native":
        return len(CEFR)
    return CEFR.index(level) + 1 if level in CEFR else 0


@dataclass(frozen=True, slots=True)
class Span:
    """One job: its months, its weight (internships count half), what it shows."""

    first: int
    last: int
    weight: float
    skills: frozenset[str]
    title: str


@dataclass
class Candidate:
    skills: dict[str, set[UUID]] = field(default_factory=dict)  # skill -> evidence fact ids
    declared_only: set[str] = field(default_factory=set)  # listed, never shown in experience
    project_skills: set[str] = field(default_factory=set)
    experience_months: int = 0
    spans: list[Span] = field(default_factory=list)
    experiences: int = 0
    education_level: int | None = None
    educations: int = 0
    projects: int = 0
    languages: dict[str, str] = field(default_factory=dict)  # ISO code -> CEFR or "native"
    experience_stems: set[str] = field(default_factory=set)
    facts_used: int = 0

    def add_skill(self, name: str, fact_id: UUID) -> None:
        self.skills.setdefault(name, set()).add(fact_id)

    def with_implied(self) -> dict[str, set[UUID]]:
        """Skills plus what they imply, each implied one carrying its source's evidence."""
        result = {name: set(ids) for name, ids in self.skills.items()}
        changed = True
        while changed:
            changed = False
            for name in list(result):
                skill = BY_NAME.get(name)
                for implied in skill.implies if skill else ():
                    target = result.setdefault(implied, set())
                    before = len(target)
                    target |= result[name]
                    changed = changed or len(target) != before
        return result


def _months(start: str | None, end: str | None, today: date) -> tuple[int, int] | None:
    """A start-end span as month indexes (ongoing ends today); None without a start."""
    if not start:
        return None
    y, m = (int(x) for x in start.split("-"))
    first = y * 12 + m - 1
    if end:
        y, m = (int(x) for x in end.split("-"))
        last = y * 12 + m - 1
    else:
        last = today.year * 12 + today.month - 1
    return (first, max(first, last))


def merged_months(spans: list[Span]) -> int:
    """Total months over possibly overlapping spans; each month counts at its best weight."""
    weight_by_month: dict[int, float] = {}
    for span in spans:
        for month in range(span.first, span.last + 1):
            weight_by_month[month] = max(weight_by_month.get(month, 0.0), span.weight)
    return round(sum(weight_by_month.values()))


_HALF = {EmploymentType.INTERNSHIP, EmploymentType.APPRENTICESHIP, EmploymentType.PART_TIME}


def build_candidate(facts: list[Fact], today: date) -> Candidate:
    c = Candidate()
    for fact in facts:
        if fact.origin.provenance not in PROTECTED:
            continue
        c.facts_used += 1
        f = fact.fields
        if isinstance(f, SkillFields):
            exact = canonical(f.name)
            for name in {exact} if exact else find_skills(f.name):
                c.add_skill(name, fact.id)
                c.declared_only.add(name)
        elif isinstance(f, ExperienceFields):
            c.experiences += 1
            text = f"{f.title}\n{f.description or ''}"
            for name in find_skills(text):
                c.add_skill(name, fact.id)
            c.experience_stems |= stems(text)
            months = _months(f.start_ym, f.end_ym, today)
            if months:
                weight = 0.5 if f.employment_type in _HALF else 1.0
                found = frozenset(find_skills(text))
                c.spans.append(Span(months[0], months[1], weight, found, f.title))
        elif isinstance(f, AchievementFields):
            for name in find_skills(f.text):
                c.add_skill(name, fact.id)
            c.experience_stems |= stems(f.text)
        elif isinstance(f, ProjectFields):
            c.projects += 1
            text = f"{f.name}\n{f.description or ''}"
            in_project = find_skills(text)
            c.project_skills |= in_project
            for name in in_project:
                c.add_skill(name, fact.id)
            c.experience_stems |= stems(text)
        elif isinstance(f, CertificationFields):
            for name in find_skills(f.name):
                c.add_skill(name, fact.id)
        elif isinstance(f, EducationFields):
            c.educations += 1
            level = degree_level(f.degree)
            if level is not None and (c.education_level is None or level > c.education_level):
                c.education_level = level
        elif isinstance(f, LanguageFields) and f.level is not None:
            current = c.languages.get(f.language)
            if current is None or cefr_rank(f.level.value) > cefr_rank(current):
                c.languages[f.language] = f.level.value
        elif isinstance(f, LanguageFields):
            c.languages.setdefault(f.language, "")
    # A skill shown in experience, a project, an achievement or a certification is demonstrated.
    shown = {name for name, ids in c.skills.items() if len(ids) > 1}
    c.declared_only -= shown
    c.experience_months = merged_months(c.spans)
    return c
