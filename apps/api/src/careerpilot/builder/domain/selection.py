"""Choose and order the user's confirmed facts for one job. Deterministic, no model.

Nothing is written here that is not in a fact: bullets are achievement texts (or sentences of
an experience's description) copied verbatim, and copied fields equal the fact's fields.
Tailoring is selection and order only.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal
from uuid import UUID

from careerpilot.builder.domain.content import (
    CvCertification,
    CvContent,
    CvEducation,
    CvExperience,
    CvIdentity,
    CvLanguage,
    CvProject,
    CvSkill,
    CvSkillGroup,
    EvidenceKind,
    Language,
    LetterContent,
    Line,
    LineKind,
    SourceRef,
    Template,
    fact_ref,
)
from careerpilot.knowledge.domain.facts import (
    PROTECTED,
    AchievementFields,
    CertificationFields,
    EducationFields,
    ExperienceFields,
    Fact,
    FactKind,
    LanguageFields,
    ProjectFields,
    SkillFields,
)
from careerpilot.knowledge.domain.profile import ProfileFields
from careerpilot.matching.domain.requirements import Importance, read_requirements, stems
from careerpilot.matching.domain.skills import canonical, find_skills, with_implied

Pages = Literal[1, 2]


@dataclass(frozen=True, slots=True)
class Posting:
    title: str
    company: str
    description: str
    location: str | None = None


@dataclass(frozen=True, slots=True)
class Limits:
    experiences: int
    bullets_first: int
    bullets_other: int
    projects: int
    education: int
    skills: int


LIMITS: dict[int, Limits] = {
    1: Limits(experiences=4, bullets_first=4, bullets_other=2, projects=2, education=2, skills=14),
    2: Limits(experiences=7, bullets_first=6, bullets_other=4, projects=4, education=4, skills=24),
}

LABELS = {
    "en": {"relevant": "Relevant to this role", "other": "Other skills", "skills": "Skills"},
    "fr": {
        "relevant": "En lien avec le poste",
        "other": "Autres compétences",
        "skills": "Compétences",
    },
}


@dataclass(frozen=True, slots=True)
class _Target:
    skills: dict[str, Importance]  # canonical name -> importance, as the posting asks
    implied: set[str]  # what the posting's skills imply (SQL for PostgreSQL...)
    stems: set[str]

    def relevance(self, text: str) -> int:
        found = find_skills(text)
        hits = len(found & (set(self.skills) | self.implied))
        return 3 * hits + min(len(stems(text) & self.stems), 5)


def target_of(posting: Posting) -> _Target:
    req = read_requirements(
        title=posting.title, description=posting.description, location=posting.location
    )
    return _Target(
        skills=dict(req.skills),
        implied=with_implied(set(req.skills)),
        stems=stems(f"{posting.title}\n{posting.description}"),
    )


def protected(facts: Iterable[Fact]) -> list[Fact]:
    return [f for f in facts if f.origin.provenance in PROTECTED]


def _end_key(start: str | None, end: str | None) -> tuple[str, str]:
    # Ongoing first, then the most recent end, then the most recent start.
    return (end or "9999-99", start or "0000-00")


def _recency(fact: Fact) -> tuple[str, str]:
    return _end_key(getattr(fact.fields, "start_ym", None), getattr(fact.fields, "end_ym", None))


def _clean(text: str) -> str:
    return re.sub(r"^[\s\-\u2022*\u00b7\u2013]+", "", text).strip()


_LABEL = re.compile(r"^[^\W\d_]+(?: [^\W\d_]+)? ?:\s*(.+)$", re.UNICODE)


def _is_labelled_list(sentence: str) -> bool:
    """ "Skills: Python, SQL" or "Stack : Go": a list under a label, not something that was done."""
    m = _LABEL.match(sentence)
    if not m:
        return False
    items = re.split(r"[,;/]| and | et ", m.group(1).rstrip(". "))
    return all(len(item.split()) <= 3 for item in items)


def _sentences(description: str) -> list[str]:
    parts = re.split(r"\n+|(?<=[.!?])\s+(?=[A-Z\u00c0-\u00dd])", description)
    return [
        s for s in (_clean(p) for p in parts) if 3 <= len(s) <= 600 and not _is_labelled_list(s)
    ]


def _identity(profile: ProfileFields) -> CvIdentity:
    name = " ".join(p for p in (profile.first_name, profile.last_name) if p) or "Your name"
    location = ", ".join(p for p in (profile.city, profile.country) if p) or None
    links = [u for u in (profile.linkedin_url, profile.website_url) if u]
    return CvIdentity(
        name=name,
        headline=profile.headline,
        email=str(profile.email_public) if profile.email_public else None,
        phone=profile.phone,
        location=location,
        links=links,
    )


def _profile_line(profile: ProfileFields, field: str) -> Line | None:
    value = getattr(profile, field)
    if not value:
        return None
    return Line(text=value[:600], sources=[SourceRef(kind=EvidenceKind.PROFILE, ref=field)])


def build_cv(
    facts: list[Fact],
    profile: ProfileFields,
    posting: Posting,
    *,
    language: Language = "en",
    template: Template = Template.CLASSIC,
    max_pages: Pages = 1,
) -> CvContent:
    mine = protected(facts)
    target = target_of(posting)
    limits = LIMITS[max_pages]
    by_kind: dict[FactKind, list[Fact]] = {}
    for fact in mine:
        by_kind.setdefault(fact.kind, []).append(fact)
    achievements: dict[UUID, list[Fact]] = {}
    for fact in by_kind.get(FactKind.ACHIEVEMENT, []):
        if not isinstance(fact.fields, AchievementFields):
            continue
        # A labelled list ("Skills: Python, SQL") is shown in the skills section, not as a result.
        if _is_labelled_list(fact.fields.text):
            continue
        achievements.setdefault(fact.fields.experience_id, []).append(fact)

    experiences = _experiences(by_kind.get(FactKind.EXPERIENCE, []), achievements, target, limits)
    return CvContent(
        language=language,
        template=template,
        max_pages=max_pages,
        identity=_identity(profile),
        summary=_profile_line(profile, "summary"),
        experiences=experiences,
        education=_education(by_kind.get(FactKind.EDUCATION, []), limits),
        projects=_projects(by_kind.get(FactKind.PROJECT, []), target, limits),
        skills=_skills(by_kind.get(FactKind.SKILL, []), target, limits, language),
        languages=[
            CvLanguage(
                fact_id=f.id,
                language=f.fields.language,
                level=f.fields.level.value if f.fields.level else None,
            )
            for f in by_kind.get(FactKind.LANGUAGE, [])
            if isinstance(f.fields, LanguageFields)
        ][:8],
        certifications=[
            CvCertification(
                fact_id=f.id,
                name=f.fields.name,
                issuer=f.fields.issuer,
                issued_ym=f.fields.issued_ym,
            )
            for f in sorted(
                by_kind.get(FactKind.CERTIFICATION, []),
                key=lambda f: getattr(f.fields, "issued_ym", None) or "",
                reverse=True,
            )
            if isinstance(f.fields, CertificationFields)
        ][:8],
    )


def _experiences(
    facts: list[Fact], achievements: dict[UUID, list[Fact]], target: _Target, limits: Limits
) -> list[CvExperience]:
    scored: list[tuple[int, Fact]] = []
    for fact in facts:
        if not isinstance(fact.fields, ExperienceFields):
            continue
        f = fact.fields
        text = " ".join(
            [f.title, f.description or ""]
            + [
                a.fields.text
                for a in achievements.get(fact.id, [])
                if isinstance(a.fields, AchievementFields)
            ]
        )
        scored.append((target.relevance(text), fact))
    recent = sorted(scored, key=lambda s: _recency(s[1]), reverse=True)
    keep: list[Fact] = [recent[0][1]] if recent else []
    # Then the most relevant, recent first on ties.
    for _, fact in sorted(recent[1:], key=lambda s: -s[0]):
        if len(keep) >= limits.experiences:
            break
        keep.append(fact)
    keep.sort(key=_recency, reverse=True)

    out: list[CvExperience] = []
    for i, fact in enumerate(keep):
        if not isinstance(fact.fields, ExperienceFields):
            continue
        f = fact.fields
        cap = limits.bullets_first if i == 0 else limits.bullets_other
        candidates: list[tuple[int, int, Line]] = []
        for order, ach in enumerate(achievements.get(fact.id, [])):
            if not isinstance(ach.fields, AchievementFields):
                continue
            text = _clean(ach.fields.text)[:600]
            if text:
                candidates.append(
                    (target.relevance(text), order, Line(text=text, sources=[fact_ref(ach.id)]))
                )
        if not candidates and f.description:
            for order, sentence in enumerate(_sentences(f.description)):
                candidates.append(
                    (
                        target.relevance(sentence),
                        order,
                        Line(text=sentence, sources=[fact_ref(fact.id)]),
                    )
                )
        best = sorted(candidates, key=lambda c: (-c[0], c[1]))[:cap]
        out.append(
            CvExperience(
                fact_id=fact.id,
                company=f.company,
                title=f.title,
                location=f.location,
                start_ym=f.start_ym,
                end_ym=f.end_ym,
                bullets=[line for _, _, line in sorted(best, key=lambda c: c[1])],
            )
        )
    return out


def _education(facts: list[Fact], limits: Limits) -> list[CvEducation]:
    out = []
    for fact in sorted(facts, key=_recency, reverse=True):
        if not isinstance(fact.fields, EducationFields):
            continue
        f = fact.fields
        out.append(
            CvEducation(
                fact_id=fact.id,
                institution=f.institution,
                degree=f.degree,
                field=f.field,
                start_ym=f.start_ym,
                end_ym=f.end_ym,
                grade=f.grade,
            )
        )
    return out[: limits.education]


def _projects(facts: list[Fact], target: _Target, limits: Limits) -> list[CvProject]:
    scored = []
    for fact in facts:
        if not isinstance(fact.fields, ProjectFields):
            continue
        relevance = target.relevance(f"{fact.fields.name} {fact.fields.description or ''}")
        if relevance > 0:
            scored.append((relevance, fact))
    out = []
    for _, fact in sorted(scored, key=lambda s: -s[0])[: limits.projects]:
        if not isinstance(fact.fields, ProjectFields):
            continue
        f = fact.fields
        bullets = [
            Line(text=s, sources=[fact_ref(fact.id)]) for s in _sentences(f.description or "")[:2]
        ]
        out.append(CvProject(fact_id=fact.id, name=f.name, url=f.url, bullets=bullets))
    return out


def _skills(
    facts: list[Fact], target: _Target, limits: Limits, language: Language
) -> list[CvSkillGroup]:
    # Required before nice-to-have, then by name: the same draft every time.
    wanted = sorted(
        target.skills, key=lambda n: (target.skills[n] is not Importance.REQUIRED, n.casefold())
    )
    relevant: list[tuple[int, CvSkill]] = []
    other: list[tuple[tuple[int, int, str], CvSkill]] = []
    seen: set[str] = set()
    for fact in facts:
        if not isinstance(fact.fields, SkillFields):
            continue
        f = fact.fields
        key = f.name.casefold()
        if key in seen:
            continue
        seen.add(key)
        skill = CvSkill(fact_id=fact.id, name=f.name)
        name = canonical(f.name)
        mine = with_implied({name}) if name else set()
        hit = next((i for i, w in enumerate(wanted) if w in mine), None)
        if hit is not None:
            relevant.append((hit, skill))
        else:
            other.append(((-(f.proficiency or 0), -(f.years or 0), f.name.casefold()), skill))
    labels = LABELS[language]
    first = [s for _, s in sorted(relevant, key=lambda r: r[0])][: limits.skills]
    rest = [s for _, s in sorted(other, key=lambda r: r[0])][: max(0, limits.skills - len(first))]
    if not first:
        return [CvSkillGroup(label=labels["skills"], skills=rest)] if rest else []
    groups = [CvSkillGroup(label=labels["relevant"], skills=first)]
    if rest:
        groups.append(CvSkillGroup(label=labels["other"], skills=rest))
    return groups


# ----- letter ----------------------------------------------------------------------------------

COURTESY: dict[str, dict[str, str]] = {
    "en": {
        "greeting": "Dear Hiring Manager,",
        "opening": "I am applying for the {title} position at {company}.",
        "interest": "I would welcome the chance to discuss how I could contribute to {company}.",
        "closing": "Yours sincerely,",
    },
    "fr": {
        "greeting": "Madame, Monsieur,",
        "opening": "Je vous propose ma candidature au poste de {title} chez {company}.",
        "interest": (
            "Je me tiens à votre disposition pour échanger sur ce que je pourrais apporter "
            "à {company}."
        ),
        "closing": (
            "Je vous prie d'agréer, Madame, Monsieur, l'expression de mes salutations distinguées."
        ),
    },
}

CLAIMS: dict[str, dict[str, str]] = {
    "en": {
        "skills": "My background includes {skills}, which the role asks for.",
        "role_now": "I currently work as {title} at {company}.",
        "role_past": "I worked as {title} at {company}.",
        "role_also": "I also work as {title} at {company}.",
        "result": "One result from this role: {text}",
        "education": "My education: {education}.",
    },
    "fr": {
        "skills": "Mon parcours comprend {skills}, que le poste demande.",
        "role_now": "J'occupe actuellement le poste de {title} chez {company}.",
        "role_past": "J'ai occupé le poste de {title} chez {company}.",
        "role_also": "J'occupe également le poste de {title} chez {company}.",
        "result": "Un résultat de ce poste : {text}",
        "education": "Ma formation : {education}.",
    },
}

MONTHS = {
    "en": "January February March April May June July August September October November December",
    "fr": "janvier février mars avril mai juin juillet août septembre octobre novembre décembre",
}


def letter_date(today: date, language: Language) -> str:
    month = MONTHS[language].split()[today.month - 1]
    return (
        f"{month} {today.day}, {today.year}"
        if language == "en"
        else f"{today.day} {month} {today.year}"
    )


def courtesy_texts(language: Language, title: str, company: str) -> set[str]:
    return {t.format(title=title, company=company) for t in COURTESY[language].values()}


def _join(items: list[str], language: Language) -> str:
    if len(items) <= 1:
        return "".join(items)
    last = " and " if language == "en" else " et "
    return ", ".join(items[:-1]) + last + items[-1]


def build_letter(cv: CvContent, facts: list[Fact], posting: Posting, today: date) -> LetterContent:
    """A plain first draft from the CV's selection: the user is expected to edit it."""
    lang = cv.language
    words, claims = COURTESY[lang], CLAIMS[lang]
    fmt = {"title": posting.title, "company": posting.company}

    def courtesy(key: str) -> Line:
        return Line(
            text=words[key].format(**fmt),
            sources=[
                SourceRef(kind=EvidenceKind.POSTING, ref="title"),
                SourceRef(kind=EvidenceKind.POSTING, ref="company"),
            ]
            if "{" in words[key]
            else [],
            kind=LineKind.COURTESY,
        )

    first: list[Line] = [courtesy("opening")]
    if cv.skills and cv.skills[0].label == LABELS[lang]["relevant"]:
        chosen = cv.skills[0].skills[:5]
        first.append(
            Line(
                text=claims["skills"].format(skills=_join([s.name for s in chosen], lang)),
                sources=[fact_ref(s.fact_id) for s in chosen],
            )
        )

    achievements = {str(f.id) for f in facts if f.kind is FactKind.ACHIEVEMENT}
    middle: list[Line] = []
    current = 0
    for exp in cv.experiences[:2]:
        if exp.end_ym is None:
            key = "role_now" if current == 0 else "role_also"
            current += 1
        else:
            key = "role_past"
        middle.append(
            Line(
                text=claims[key].format(title=exp.title, company=exp.company),
                sources=[fact_ref(exp.fact_id)],
            )
        )
        # Quote a result only from an achievement, never from a description sentence.
        results = [b for b in exp.bullets if any(src.ref in achievements for src in b.sources)]
        if results:
            bullet = results[0]
            middle.append(
                Line(
                    text=claims["result"].format(text=bullet.text.rstrip(".")) + ".",
                    sources=bullet.sources,
                )
            )
    if cv.education:
        edu = cv.education[0]
        parts = [p for p in (edu.degree, edu.field) if p]
        education = ", ".join([" ".join(parts), edu.institution] if parts else [edu.institution])
        middle.append(
            Line(
                text=claims["education"].format(education=education),
                sources=[fact_ref(edu.fact_id)],
            )
        )

    paragraphs = [first] + ([middle] if middle else []) + [[courtesy("interest")]]
    return LetterContent(
        language=lang,
        sender=cv.identity,
        company=posting.company,
        job_title=posting.title,
        date=letter_date(today, lang),
        greeting=courtesy("greeting"),
        paragraphs=paragraphs,
        closing=courtesy("closing"),
        signature=cv.identity.name,
    )
