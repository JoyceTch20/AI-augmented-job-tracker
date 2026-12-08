"""The compatibility score: deterministic, weighted, explained (FR-03).

`score = round(100 * sum(w * v) / sum(w))` over the dimensions with data. A dimension with no
data (the posting does not say, or the user has not told us) is left out: it lowers the
confidence, never the score. Eligibility flags are shown, never subtracted. The explanation is
built from the breakdown, so it cannot claim anything the numbers do not show.
"""

import re
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields, RemotePolicy
from careerpilot.matching.domain.candidate import Candidate, Span, cefr_rank, merged_months
from careerpilot.matching.domain.requirements import (
    SENIORITY_ORDER,
    Importance,
    Requirements,
    Seniority,
    country_of,
)
from careerpilot.matching.domain.skills import family, fold, with_implied

ENGINE_VERSION = 1  # bump when the scoring logic changes: stored results become stale
CONFIG_VERSION = 1  # bump when preset weights change


class Dimension(StrEnum):
    SKILLS = "skills"
    EXPERIENCE = "experience"
    EDUCATION = "education"
    PROJECTS = "projects"
    RESPONSIBILITIES = "responsibilities"
    INDUSTRY = "industry"
    SENIORITY = "seniority"
    LOCATION = "location"
    CONTRACT = "contract"
    PREFERENCES = "preferences"


LABELS = {
    Dimension.SKILLS: "Skills",
    Dimension.EXPERIENCE: "Experience",
    Dimension.EDUCATION: "Education",
    Dimension.PROJECTS: "Projects",
    Dimension.RESPONSIBILITIES: "Responsibilities",
    Dimension.INDUSTRY: "Industry",
    Dimension.SENIORITY: "Seniority",
    Dimension.LOCATION: "Location",
    Dimension.CONTRACT: "Contract",
    Dimension.PREFERENCES: "Your preferences",
}

D = Dimension
PRESETS: dict[str, dict[Dimension, int]] = {
    "balanced": {
        D.SKILLS: 35,
        D.EXPERIENCE: 15,
        D.EDUCATION: 5,
        D.PROJECTS: 5,
        D.RESPONSIBILITIES: 5,
        D.INDUSTRY: 5,
        D.SENIORITY: 5,
        D.LOCATION: 10,
        D.CONTRACT: 5,
        D.PREFERENCES: 5,
    },
    "skills_first": {
        D.SKILLS: 50,
        D.EXPERIENCE: 15,
        D.EDUCATION: 5,
        D.PROJECTS: 10,
        D.RESPONSIBILITIES: 5,
        D.INDUSTRY: 2,
        D.SENIORITY: 3,
        D.LOCATION: 3,
        D.CONTRACT: 1,
        D.PREFERENCES: 1,
    },
    "preferences_first": {
        D.SKILLS: 25,
        D.EXPERIENCE: 10,
        D.EDUCATION: 5,
        D.PROJECTS: 3,
        D.RESPONSIBILITIES: 3,
        D.INDUSTRY: 10,
        D.SENIORITY: 10,
        D.LOCATION: 15,
        D.CONTRACT: 10,
        D.PREFERENCES: 5,
    },
}
PRESET_LABELS = {
    "balanced": "Balanced",
    "skills_first": "Skills first",
    "preferences_first": "My preferences first",
}
DEFAULT_PRESET = "balanced"

SUBSTANCE = frozenset({Dimension.SKILLS, Dimension.EXPERIENCE, Dimension.EDUCATION})
# Word overlap is a weak signal: it counts in the score, but is never called a strength or a
# weakness on its own.
NOT_HIGHLIGHTED = frozenset({Dimension.RESPONSIBILITIES})
REQUIRED_WEIGHT = 1.0
PREFERRED_WEIGHT = 0.5
TRANSFERABLE_VALUE = 0.5


class SkillStatus(StrEnum):
    MATCHED = "matched"
    TRANSFERABLE = "transferable"
    MISSING = "missing"


@dataclass(frozen=True, slots=True)
class SkillMatch:
    requirement: str
    importance: Importance
    status: SkillStatus
    evidence_fact_ids: list[str]
    similarity: float
    via: str | None = None  # for transferable: the user's skill in the same family


@dataclass(frozen=True, slots=True)
class DimensionScore:
    value: float | None  # 0..1, None: no data
    weight: int
    rationale: str


class FlagCode(StrEnum):
    WORK_PERMIT = "work_permit"
    LANGUAGE = "language"
    DEGREE = "degree"
    EXCLUDED_COMPANY = "excluded_company"


@dataclass(frozen=True, slots=True)
class EligibilityFlag:
    code: FlagCode
    severity: str  # "warning": a stated requirement the profile does not meet; "info": unknown
    message: str


@dataclass(frozen=True, slots=True)
class PostingView:
    title: str
    company: str
    description: str
    location: str | None
    remote: str  # onsite / hybrid / remote / unknown
    employment_type: str | None = None


@dataclass
class MatchResult:
    score: int | None
    confidence: float
    preset: str
    sub_scores: dict[str, DimensionScore]
    skills: list[SkillMatch]
    strengths: list[str]
    weaknesses: list[str]
    eligibility: list[EligibilityFlag]
    explanation: str
    unknown: list[str] = field(default_factory=list)
    engine_version: int = ENGINE_VERSION
    config_version: int = CONFIG_VERSION

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


# --- dimensions ------------------------------------------------------------------------------


def _skills(req: Requirements, cand: Candidate) -> tuple[float | None, str, list[SkillMatch]]:
    if not req.skills:
        return None, "The posting names no skills we recognise.", []
    if not cand.skills:
        return None, "Add your skills and experience to compare.", []
    have = cand.with_implied()
    families = {family(name): name for name in have if family(name)}
    matches: list[SkillMatch] = []
    total = got = 0.0
    for name, importance in sorted(req.skills.items(), key=lambda kv: (kv[1] != "required", kv[0])):
        weight = REQUIRED_WEIGHT if importance is Importance.REQUIRED else PREFERRED_WEIGHT
        total += weight
        if name in have:
            got += weight
            ids = sorted(str(i) for i in have[name])
            matches.append(SkillMatch(name, importance, SkillStatus.MATCHED, ids, 1.0))
        elif family(name) in families:
            got += weight * TRANSFERABLE_VALUE
            via = families[family(name)]
            ids = sorted(str(i) for i in have[via])
            matches.append(
                SkillMatch(name, importance, SkillStatus.TRANSFERABLE, ids, TRANSFERABLE_VALUE, via)
            )
        else:
            matches.append(SkillMatch(name, importance, SkillStatus.MISSING, [], 0.0))
    required = [m for m in matches if m.importance is Importance.REQUIRED]
    matched_required = sum(m.status is SkillStatus.MATCHED for m in required)
    close = sum(m.status is SkillStatus.TRANSFERABLE for m in required)
    rationale = (
        f"{matched_required} of {len(required)} required skills"
        + (f" ({close} more close to one you have)" if close else "")
        + (
            f", {sum(m.status is SkillStatus.MATCHED for m in matches) - matched_required} "
            f"of {len(matches) - len(required)} nice-to-have"
            if len(matches) > len(required)
            else ""
        )
        + "."
    )
    return got / total, rationale, matches


def _relevant(span: Span, req: Requirements, title: str) -> bool:
    """A job counts toward the years asked if it used a skill the posting names, or had a
    similar title. Without named skills, every job counts."""
    if not req.skills:
        return True
    if with_implied(set(span.skills)) & set(req.skills):
        return True
    return bool(_title_words(title) & _title_words(span.title))


# Words every title shares: "Data Engineer" and "DevOps Engineer" are not the same job.
_GENERIC_TITLE_TEXT = (
    "engineer engineering developer developpeur developpeuse ingenieur ingenieure manager "
    "senior junior lead staff principal head analyst analyste specialist consultant intern "
    "internship stagiaire stage responsable chef charge chargee assistant associate officer "
    "executive director directeur directrice expert confirme"
)
_GENERIC_TITLE = frozenset(_GENERIC_TITLE_TEXT.split())


def _title_words(title: str) -> set[str]:
    return {w for w in fold(title).split() if len(w) > 2 and w not in _GENERIC_TITLE}


def _experience(req: Requirements, cand: Candidate, title: str) -> tuple[float | None, str]:
    if req.min_years is None:
        return None, "The posting does not say how much experience it wants."
    if cand.experiences == 0 or cand.experience_months == 0:
        return None, f"{req.min_years}+ years asked; add your experience (with dates) to compare."
    relevant = [s for s in cand.spans if _relevant(s, req, title)]
    years = merged_months(relevant) / 12
    value = min(1.0, years / req.min_years)
    if not relevant:
        return 0.0, (
            f"{req.min_years}+ years asked; none of your experience uses the skills named."
        )
    return value, f"About {_years(years)} of relevant experience for {req.min_years}+ asked."


def _years(years: float) -> str:
    rounded = round(years * 2) / 2
    text = f"{rounded:g}"
    return f"{text} year" if rounded == 1 else f"{text} years"


def _education(req: Requirements, cand: Candidate) -> tuple[float | None, str]:
    if req.degree_level is None:
        return None, "The posting names no degree."
    if cand.education_level is None:
        return None, f"A bac+{req.degree_level} level is asked; your degree level is not known."
    if cand.education_level >= req.degree_level:
        return 1.0, f"Your degree (bac+{cand.education_level}) meets bac+{req.degree_level}."
    gap = req.degree_level - cand.education_level
    value = 0.5 if gap <= 2 else 0.0
    return value, f"Bac+{req.degree_level} asked; your highest is bac+{cand.education_level}."


def _projects(req: Requirements, cand: Candidate) -> tuple[float | None, str]:
    if not req.skills or cand.projects == 0:
        return None, "No projects to compare." if req.skills else "The posting names no skills."
    shown = with_implied(cand.project_skills)
    total = sum(1.0 if i is Importance.REQUIRED else 0.5 for i in req.skills.values())
    got = sum(1.0 if i is Importance.REQUIRED else 0.5 for n, i in req.skills.items() if n in shown)
    count = sum(1 for n in req.skills if n in shown)
    return got / total, f"Your projects show {count} of the {len(req.skills)} skills named."


def _responsibilities(req: Requirements, cand: Candidate) -> tuple[float | None, str]:
    if not cand.experience_stems or not req.keywords:
        return None, "Not enough text in your experience to compare."
    common = [k for k in req.keywords if k in cand.experience_stems]
    target = max(5, len(req.keywords) // 2)
    value = min(1.0, len(common) / target)
    return (
        value,
        f"{len(common)} of the posting's {len(req.keywords)} key words appear in your experience.",
    )


def _industry(posting: PostingView, prefs: PreferenceFields) -> tuple[float | None, str]:
    if not prefs.industries:
        return None, "You have not chosen industries."
    text = fold(f"{posting.company} {posting.title} {posting.description}")
    for industry in prefs.industries:
        if re.search(rf"(?<![a-z0-9]){re.escape(fold(industry).strip())}(?![a-z0-9])", text):
            return 1.0, f"Mentions {industry}, one of your industries."
    return None, "The posting does not mention your industries (not counted)."


def _seniority(req: Requirements, prefs: PreferenceFields) -> tuple[float | None, str]:
    if req.seniority is None:
        return None, "The posting's level is not clear."
    wanted = [Seniority(s.value) for s in prefs.seniority]
    if not wanted:
        return None, f"A {req.seniority.value} role; you have not chosen levels."
    distance = min(
        abs(SENIORITY_ORDER.index(req.seniority) - SENIORITY_ORDER.index(w)) for w in wanted
    )
    value = 1.0 if distance == 0 else 0.5 if distance == 1 else 0.0
    return (
        value,
        f"A {req.seniority.value} role; you look for {', '.join(w.value for w in wanted)}.",
    )


def _location(
    posting: PostingView, profile: ProfileFields, prefs: PreferenceFields
) -> tuple[float | None, str]:
    if posting.remote == "remote":
        return 1.0, "Fully remote."
    if not posting.location:
        return None, "The posting gives no location."
    targets = [p.label for p in prefs.locations] + ([profile.city] if profile.city else [])
    if not targets:
        return None, "You have not said where you want to work."
    where = fold(posting.location)
    for label in targets:
        f = fold(label).strip()
        if f and (
            re.search(rf"(?<![a-z0-9]){re.escape(f)}(?![a-z0-9])", where) or where.strip() in f
        ):
            return 1.0, f"In {label}, where you want to work."
    country = country_of(posting.location)
    same_country = country is not None and any(country_of(t) == country for t in targets)
    if profile.willing_to_relocate:
        return 0.6, f"In {posting.location}; you are open to relocating."
    if same_country:
        return 0.4, f"In {posting.location}: same country, another city."
    return 0.0, f"In {posting.location}, outside the places you chose."


CONTRACT_LABELS = {
    "cdi": "permanent (CDI)",
    "cdd": "fixed-term (CDD)",
    "freelance": "freelance",
    "internship": "internship",
    "apprenticeship": "apprenticeship",
    "interim": "temporary (interim)",
}


def _contract(req: Requirements, prefs: PreferenceFields) -> tuple[float | None, str]:
    if req.contract is None:
        return None, "The contract type is not stated."
    label = CONTRACT_LABELS[req.contract.value]
    wanted = [c.value for c in prefs.contract_types]
    if not wanted:
        return None, f"A {label} contract; you have not chosen contract types."
    if req.contract.value in wanted:
        return 1.0, f"A {label} contract, as you want."
    return 0.0, f"A {label} contract; you want {', '.join(CONTRACT_LABELS[w] for w in wanted)}."


_REMOTE_FIT = {
    ("remote", "remote"): 1.0,
    ("remote", "hybrid"): 0.5,
    ("remote", "onsite"): 0.0,
    ("hybrid", "remote"): 1.0,
    ("hybrid", "hybrid"): 1.0,
    ("hybrid", "onsite"): 0.5,
    ("onsite", "remote"): 0.5,
    ("onsite", "hybrid"): 1.0,
    ("onsite", "onsite"): 1.0,
}


def _same_company(a: str, b: str) -> bool:
    return fold(a).strip() == fold(b).strip()


def _preferences(posting: PostingView, prefs: PreferenceFields) -> tuple[float | None, str]:
    parts: list[float] = []
    notes: list[str] = []
    policy = prefs.remote_policy
    if policy and policy is not RemotePolicy.ANY and posting.remote != "unknown":
        fit = _REMOTE_FIT[(policy.value, posting.remote)]
        parts.append(fit)
        notes.append(f"{posting.remote} for your {policy.value} preference")
    if any(_same_company(c, posting.company) for c in prefs.preferred_companies):
        parts.append(1.0)
        notes.append("a company you like")
    if any(_same_company(c, posting.company) for c in prefs.excluded_companies):
        parts.append(0.0)
        notes.append("a company you excluded")
    if prefs.target_titles:
        title = fold(posting.title)
        hit = any(all(w in title.split() for w in fold(t).split()) for t in prefs.target_titles)
        parts.append(1.0 if hit else 0.3)
        notes.append("matches a target title" if hit else "not one of your target titles")
    if not parts:
        return None, "No preference applies."
    return sum(parts) / len(parts), "; ".join(notes).capitalize() + "."


# --- eligibility -------------------------------------------------------------------------------

COUNTRY_LABELS = {
    "FR": "France",
    "GB": "the United Kingdom",
    "DE": "Germany",
    "NL": "the Netherlands",
    "BE": "Belgium",
    "CH": "Switzerland",
    "ES": "Spain",
    "IE": "Ireland",
    "US": "the United States",
    "CA": "Canada",
    "LU": "Luxembourg",
}

LANGUAGE_LABELS = {
    "en": "English",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "zh": "Chinese",
    "ja": "Japanese",
    "ar": "Arabic",
}


def _eligibility(
    req: Requirements,
    cand: Candidate,
    posting: PostingView,
    profile: ProfileFields,
    prefs: PreferenceFields,
) -> list[EligibilityFlag]:
    flags: list[EligibilityFlag] = []
    allowed = {c.upper() for c in profile.work_authorized_countries}
    if req.country and allowed and req.country not in allowed and posting.remote != "remote":
        flags.append(
            EligibilityFlag(
                FlagCode.WORK_PERMIT,
                "warning",
                f"The job is in {COUNTRY_LABELS.get(req.country, req.country)}; your profile "
                "does not list it among the countries you can work in.",
            )
        )
    elif req.work_permit_required and not allowed:
        flags.append(
            EligibilityFlag(
                FlagCode.WORK_PERMIT,
                "info",
                "The posting asks for the right to work; add the countries you can work in to "
                "your profile.",
            )
        )
    for lang in req.languages:
        if not lang.mandatory:
            continue
        name = LANGUAGE_LABELS.get(lang.language, lang.language)
        have = cand.languages.get(lang.language)
        if have is None:
            flags.append(
                EligibilityFlag(
                    FlagCode.LANGUAGE,
                    "warning" if cand.languages else "info",
                    f"{name} ({lang.level}) is asked; it is not in your languages."
                    if cand.languages
                    else f"{name} ({lang.level}) is asked; list your languages to check.",
                )
            )
        elif have and cefr_rank(have) < cefr_rank(lang.level):
            flags.append(
                EligibilityFlag(
                    FlagCode.LANGUAGE,
                    "warning",
                    f"{name} {lang.level} is asked; your level is {have}.",
                )
            )
    if req.degree_mandatory and req.degree_level is not None:
        if cand.education_level is None:
            flags.append(
                EligibilityFlag(
                    FlagCode.DEGREE,
                    "info",
                    f"A bac+{req.degree_level} degree is required; your degree level is not known.",
                )
            )
        elif cand.education_level < req.degree_level:
            flags.append(
                EligibilityFlag(
                    FlagCode.DEGREE,
                    "warning",
                    f"A bac+{req.degree_level} degree is required; "
                    f"yours is bac+{cand.education_level}.",
                )
            )
    if any(_same_company(c, posting.company) for c in prefs.excluded_companies):
        flags.append(
            EligibilityFlag(
                FlagCode.EXCLUDED_COMPANY, "warning", f"You excluded {posting.company}."
            )
        )
    return flags


# --- the score --------------------------------------------------------------------------------


def confidence_label(confidence: float) -> str:
    return "high" if confidence >= 0.7 else "medium" if confidence >= 0.4 else "low"


def compute_match(
    posting: PostingView,
    req: Requirements,
    cand: Candidate,
    profile: ProfileFields,
    prefs: PreferenceFields,
    preset: str = DEFAULT_PRESET,
) -> MatchResult:
    weights = PRESETS.get(preset) or PRESETS[DEFAULT_PRESET]
    skill_value, skill_why, skills = _skills(req, cand)
    raw: dict[Dimension, tuple[float | None, str]] = {
        D.SKILLS: (skill_value, skill_why),
        D.EXPERIENCE: _experience(req, cand, posting.title),
        D.EDUCATION: _education(req, cand),
        D.PROJECTS: _projects(req, cand),
        D.RESPONSIBILITIES: _responsibilities(req, cand),
        D.INDUSTRY: _industry(posting, prefs),
        D.SENIORITY: _seniority(req, prefs),
        D.LOCATION: _location(posting, profile, prefs),
        D.CONTRACT: _contract(req, prefs),
        D.PREFERENCES: _preferences(posting, prefs),
    }
    sub = {
        d.value: DimensionScore(None if v is None else round(v, 3), weights[d], why)
        for d, (v, why) in raw.items()
    }
    known = {d: v for d, (v, _) in raw.items() if v is not None and weights[d] > 0}
    known_weight = sum(weights[d] for d in known)
    # Logistics alone (place, contract, level) say nothing about fit: without at least one of
    # skills, experience or education to compare, there is no score.
    if not known.keys() & SUBSTANCE:
        known_weight = 0
    total_weight = sum(weights.values())
    score = (
        round(100 * sum(weights[d] * v for d, v in known.items()) / known_weight)
        if known_weight
        else None
    )
    # Thin profiles make every comparison shakier.
    data_factor = 1.0 if cand.facts_used >= 5 else 0.5 + 0.1 * cand.facts_used
    confidence = round(known_weight / total_weight * data_factor, 2)

    strengths = [
        f"{LABELS[d]}: {raw[d][1]}"
        for d in sorted(known, key=lambda d: -weights[d])
        if known[d] >= 0.75 and d not in NOT_HIGHLIGHTED
    ][:4]
    weaknesses = [
        f"{LABELS[d]}: {raw[d][1]}"
        for d in sorted(known, key=lambda d: -weights[d])
        if known[d] <= 0.4 and d not in NOT_HIGHLIGHTED
    ][:4]
    missing = [
        s.requirement
        for s in skills
        if s.status is SkillStatus.MISSING and s.importance is Importance.REQUIRED
    ]
    if missing:
        weaknesses.insert(0, "Missing required skills: " + ", ".join(missing[:6]) + ".")
    unknown = [LABELS[d] for d, (v, _) in raw.items() if v is None and weights[d] > 0]
    flags = _eligibility(req, cand, posting, profile, prefs)
    return MatchResult(
        score=score,
        confidence=confidence,
        preset=preset if preset in PRESETS else DEFAULT_PRESET,
        sub_scores=sub,
        skills=skills,
        strengths=strengths,
        weaknesses=weaknesses,
        eligibility=flags,
        explanation=_explain(score, confidence, raw, known, weights, missing, unknown, flags),
        unknown=unknown,
    )


def _clause(sentence: str) -> str:
    """A rationale as part of a longer sentence: no final stop, no capital (unless a name)."""
    text = sentence.rstrip(".")
    first = text.split(" ", 1)[0]
    acronym = len(first) > 1 and (first.isupper() or first[1:2].isupper())
    return text if acronym else text[:1].lower() + text[1:]


def _explain(
    score: int | None,
    confidence: float,
    raw: dict[Dimension, tuple[float | None, str]],
    known: dict[Dimension, float],
    weights: dict[Dimension, int],
    missing: list[str],
    unknown: list[str],
    flags: list[EligibilityFlag],
) -> str:
    if score is None:
        return (
            "Not enough information to compare this job with your profile yet. Add your "
            "skills and experience, and say what you are looking for."
        )
    by_weight = sorted(known, key=lambda d: -weights[d] * known[d])
    best = [d for d in by_weight if known[d] >= 0.75 and d not in NOT_HIGHLIGHTED][:2]
    worst = sorted(
        (d for d in known if known[d] <= 0.4 and d not in NOT_HIGHLIGHTED),
        key=lambda d: -weights[d],
    )[:2]
    parts = [f"Compatibility {score}/100, with {confidence_label(confidence)} confidence."]
    if best:
        parts.append("Strongest: " + "; ".join(_clause(raw[d][1]) for d in best) + ".")
    if worst:
        parts.append("Weakest: " + "; ".join(_clause(raw[d][1]) for d in worst) + ".")
    if missing:
        parts.append(f"Required skills not in your profile: {', '.join(missing[:4])}.")
    if unknown:
        parts.append(f"Not counted (no data): {', '.join(u.lower() for u in unknown)}.")
    warnings = [f for f in flags if f.severity == "warning"]
    if warnings:
        parts.append(f"Check: {warnings[0].message}")
    return " ".join(parts)
