"""What a posting asks for, read from its text by rules (no model involved).

Skills come from the curated list; a skill is *preferred* when every mention of it sits in a
"nice to have" line or section, otherwise *required*. Years of experience, degree level,
languages, work-permit wording, contract type and seniority are read with small, tested
patterns. Anything not found stays unknown: unknown is never counted against the user.
"""

import re
from dataclasses import dataclass, field
from enum import StrEnum

from careerpilot.matching.domain.skills import find_skills, fold


class Importance(StrEnum):
    REQUIRED = "required"
    PREFERRED = "preferred"


class Seniority(StrEnum):  # same values as the user's preferences
    INTERN = "intern"
    JUNIOR = "junior"
    MID = "mid"
    SENIOR = "senior"
    LEAD = "lead"
    EXECUTIVE = "executive"


SENIORITY_ORDER = list(Seniority)


class Contract(StrEnum):  # same values as the user's preferences
    CDI = "cdi"
    CDD = "cdd"
    FREELANCE = "freelance"
    INTERNSHIP = "internship"
    APPRENTICESHIP = "apprenticeship"
    INTERIM = "interim"


@dataclass(frozen=True, slots=True)
class LanguageRequirement:
    language: str  # ISO 639-1
    level: str  # CEFR, A1..C2
    mandatory: bool


@dataclass(frozen=True, slots=True)
class Requirements:
    skills: dict[str, Importance] = field(default_factory=dict)
    min_years: int | None = None
    degree_level: int | None = None  # years after the baccalaureate: 2, 3, 5, 8
    degree_mandatory: bool = False
    languages: tuple[LanguageRequirement, ...] = ()
    work_permit_required: bool = False
    contract: Contract | None = None
    seniority: Seniority | None = None
    country: str | None = None  # ISO 3166-1 alpha-2, from the location
    keywords: tuple[str, ...] = ()  # distinctive words, for the responsibilities overlap


EXTRACTOR_VERSION = 1

# --- sections ------------------------------------------------------------------------------

_PREFERRED = re.compile(
    r"nice[\s-]to[\s-]have|bonus|\ba plus\b|is a plus|are a plus|preferred|ideally|"
    r"would be great|desirable|good to have|un plus|un atout|apprecie|souhaite|serait un"
)
_REQUIRED_HEADER = re.compile(
    r"requirements|must[\s-]have|what you need|what we.re looking for|qualifications|"
    r"you have|your profile|profil recherche|votre profil|competences requises|prerequis|"
    r"what you.ll bring|who you are|responsibilities|missions|vos missions|about the role"
)


def _is_header(line: str) -> bool:
    words = line.split()
    return 0 < len(words) <= 8 and (
        line.rstrip().endswith(":") or line.isupper() or len(words) <= 4
    )


def skill_importance(description: str, title: str = "") -> dict[str, Importance]:
    """Each skill mentioned, required unless all its mentions are in "nice to have" context."""
    importance: dict[str, Importance] = {name: Importance.REQUIRED for name in find_skills(title)}
    in_preferred_section = False
    for raw in description.splitlines():
        line = fold(raw).strip()
        if not line:
            continue
        if _is_header(line):
            if _PREFERRED.search(line):
                in_preferred_section = True
            elif _REQUIRED_HEADER.search(line):
                in_preferred_section = False
        preferred = in_preferred_section or bool(_PREFERRED.search(line))
        for name in find_skills(raw):
            if preferred:
                importance.setdefault(name, Importance.PREFERRED)
            else:
                importance[name] = Importance.REQUIRED
    return importance


# --- years ----------------------------------------------------------------------------------

_YEARS = re.compile(
    r"(?:at least|minimum(?: of)?|min\.?|over|more than|plus de|au moins)?\s*"
    r"(\d{1,2})\s*\+?\s*(?:(?:-|to|a|à)\s*(\d{1,2})\s*\+?\s*)?"
    r"(?:years?|yrs?|ans?|annees?)\b(?P<tail>[^.\n]{0,60})"
)
_EXPERIENCE_WORD = re.compile(r"experience|expertise|background|in a similar|professional")


def min_years(text: str) -> int | None:
    """The largest lower bound in "N+ years of experience" phrases (capped at 15)."""
    found: list[int] = []
    for match in _YEARS.finditer(fold(text)):
        if not _EXPERIENCE_WORD.search(match.group("tail") + match.group(0)):
            continue
        low = int(match.group(1))
        if 0 < low <= 30:
            found.append(min(low, 15))
    return max(found) if found else None


# --- degrees --------------------------------------------------------------------------------

_DEGREES: list[tuple[int, re.Pattern[str]]] = [
    (8, re.compile(r"\bph\.?\s?d\b|doctorate|doctorat|doctoral")),
    (
        5,
        re.compile(
            r"master|\bmsc\b|\bm\.sc\b|\bmba\b|bac\s?\+\s?5|engineering degree|"
            r"diplome d.ingenieur|ecole d.ingenieur|grande ecole|\bmeng\b"
        ),
    ),
    (3, re.compile(r"bachelor|\bbsc\b|\bb\.sc\b|\bba\b|\bbs\b|licence|bac\s?\+\s?3|undergraduate")),
    (2, re.compile(r"bac\s?\+\s?2|\bbts\b|\bdut\b|associate degree|\bhnd\b")),
]
_DEGREE_CONTEXT = re.compile(
    r"degree|diplome|diploma|graduate|bac\s?\+|master|bachelor|phd|licence"
)
_MANDATORY = re.compile(r"required|must|mandatory|obligatoire|exige|requis|essential")


def degree_level(text: str | None) -> int | None:
    """Highest level named in a short text such as an education fact's degree."""
    folded = fold(text)
    levels = [level for level, pattern in _DEGREES if pattern.search(folded)]
    return max(levels) if levels else None


def degree_requirement(description: str) -> tuple[int | None, bool]:
    """The lowest level the posting accepts ("Bachelor's or Master's" -> 3), and if it is a must."""
    best: int | None = None
    mandatory = False
    for raw in description.splitlines():
        line = fold(raw)
        if not _DEGREE_CONTEXT.search(line):
            continue
        levels = [level for level, pattern in _DEGREES if pattern.search(line)]
        if not levels:
            continue
        low = min(levels)
        if best is None or low < best:
            best = low
        mandatory = mandatory or (bool(_MANDATORY.search(line)) and not _PREFERRED.search(line))
    return best, mandatory


# --- languages ------------------------------------------------------------------------------

LANGUAGE_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english", "anglais"),
    "fr": ("french", "francais"),
    "de": ("german", "allemand"),
    "es": ("spanish", "espagnol"),
    "it": ("italian", "italien"),
    "pt": ("portuguese", "portugais"),
    "nl": ("dutch", "neerlandais"),
    "zh": ("chinese", "mandarin", "chinois"),
    "ja": ("japanese", "japonais"),
    "ar": ("arabic", "arabe"),
}
_LEVEL_WORDS: list[tuple[str, re.Pattern[str]]] = [
    ("C2", re.compile(r"\bc2\b|native|mother tongue|langue maternelle")),
    (
        "C1",
        re.compile(
            r"\bc1\b|fluent|fluency|bilingual|bilingue|courant|excellent|"
            r"full professional|parfaite maitrise"
        ),
    ),
    (
        "B2",
        re.compile(
            r"\bb2\b|professional|working proficiency|good command|bon niveau|"
            r"business level|operationnel|proficien"
        ),
    ),
    ("B1", re.compile(r"\bb1\b|intermediate|intermediaire|conversational")),
    ("A2", re.compile(r"\ba2\b|basic|notions|elementary")),
]
_LANGUAGE_NEED = re.compile(
    r"speak|spoken|written|fluent|required|must|proficien|command|level|niveau|maitrise|"
    r"courant|bilingu|native|\b[abc][12]\b|communicat"
)


def _level(text: str) -> str | None:
    return next((lvl for lvl, pattern in _LEVEL_WORDS if pattern.search(text)), None)


def language_requirements(description: str) -> tuple[LanguageRequirement, ...]:
    """Languages asked for, judged clause by clause ("Fluent English; French is a plus")."""
    found: dict[str, LanguageRequirement] = {}
    for raw in description.splitlines():
        line = fold(raw)
        if not _LANGUAGE_NEED.search(line):
            continue
        for part in re.split(r"[;,()]|\.\s|\s(?:and|et|or|ou)\s", raw, flags=re.IGNORECASE):
            clause = fold(part)
            for code, names in LANGUAGE_NAMES.items():
                if not any(re.search(rf"\b{n}\b", clause) for n in names):
                    continue
                level = _level(clause) or _level(line) or "B2"
                mandatory = not _PREFERRED.search(clause)
                previous = found.get(code)
                if previous is None or (mandatory and not previous.mandatory):
                    found[code] = LanguageRequirement(code, level, mandatory)
    return tuple(found[c] for c in sorted(found))


# --- work permit, contract, seniority, country ------------------------------------------------

_PERMIT = re.compile(
    r"authori[sz]ed to work|work authori[sz]ation|right to work|eligible to work|"
    r"(?:no|not|unable to|cannot|can.t) (?:offer |provide )?(?:visa )?sponsor|"
    r"without (?:visa )?sponsorship|work permit|permis de travail|autorisation de travail"
)

_CONTRACTS: list[tuple[Contract, re.Pattern[str]]] = [
    (Contract.INTERNSHIP, re.compile(r"\bintern(ship)?\b|\bstage\b|stagiaire|working student")),
    (Contract.APPRENTICESHIP, re.compile(r"alternance|apprenti|apprenticeship|work[\s-]study")),
    (Contract.FREELANCE, re.compile(r"freelance|contractor|independant|portage")),
    (Contract.INTERIM, re.compile(r"\binterim\b|temp agency")),
    (
        Contract.CDD,
        re.compile(r"\bcdd\b|fixed[\s-]term|temporary contract|contrat a duree determinee"),
    ),
    (Contract.CDI, re.compile(r"\bcdi\b|permanent|full[\s-]time|contrat a duree indeterminee")),
]

_SENIORITY: list[tuple[Seniority, re.Pattern[str]]] = [
    (
        Seniority.INTERN,
        re.compile(r"\bintern\b|\binternship\b|stagiaire|\bstage\b|working student"),
    ),
    (
        Seniority.EXECUTIVE,
        re.compile(
            r"\bdirector\b|\bdirecteur\b|\bdirectrice\b|\bvp\b|vice president|\bhead of\b|"
            r"\bchief\b|\bcto\b|\bcfo\b|\bceo\b"
        ),
    ),
    (Seniority.LEAD, re.compile(r"\blead\b|\bstaff\b|\bprincipal\b|tech lead")),
    (Seniority.SENIOR, re.compile(r"\bsenior\b|\bsr\b|\bconfirme\b|\bexperimente\b")),
    (Seniority.JUNIOR, re.compile(r"\bjunior\b|\bjr\b|\bgraduate\b|entry[\s-]level|\bdebutant\b")),
]

_COUNTRIES: dict[str, tuple[str, ...]] = {
    "FR": (
        "france",
        "paris",
        "lyon",
        "marseille",
        "toulouse",
        "lille",
        "bordeaux",
        "nantes",
        "nice",
        "rennes",
        "strasbourg",
        "montpellier",
        "grenoble",
        "ile de france",
        "idf",
    ),
    "GB": ("united kingdom", "uk", "england", "london", "manchester", "edinburgh", "scotland"),
    "DE": ("germany", "deutschland", "allemagne", "berlin", "munich", "hamburg", "frankfurt"),
    "NL": ("netherlands", "pays bas", "amsterdam", "rotterdam", "utrecht"),
    "BE": ("belgium", "belgique", "brussels", "bruxelles", "antwerp"),
    "CH": ("switzerland", "suisse", "zurich", "geneva", "geneve", "lausanne"),
    "ES": ("spain", "espagne", "madrid", "barcelona", "barcelone"),
    "IE": ("ireland", "irlande", "dublin"),
    "US": ("united states", "usa", "new york", "san francisco", "seattle", "boston", "austin"),
    "CA": ("canada", "toronto", "montreal", "vancouver"),
    "LU": ("luxembourg",),
}


def country_of(location: str | None) -> str | None:
    folded = fold(location).replace("-", " ")
    for code, names in _COUNTRIES.items():
        if any(re.search(rf"\b{re.escape(n)}\b", folded) for n in names):
            return code
    return None


def contract_of(title: str, employment_type: str | None, description: str) -> Contract | None:
    for text in (employment_type, title, description[:3000]):
        folded = fold(text)
        for contract, pattern in _CONTRACTS:
            if pattern.search(folded):
                return contract
    return None


def seniority_of(title: str, years: int | None) -> Seniority | None:
    folded = fold(title)
    for level, pattern in _SENIORITY:
        if pattern.search(folded):
            return level
    if years is not None:
        return Seniority.SENIOR if years >= 5 else Seniority.MID if years >= 2 else Seniority.JUNIOR
    return None


# --- keywords ---------------------------------------------------------------------------------

_STOPWORDS_TEXT = """
    about above after again against all also and any are around because been before being
    below between both but can could did does doing down during each few for from further had
    has have having here how into its itself just more most must not now off once only other
    our ours out over own same should some such than that the their theirs them then there
    these they this those through too under until very was were what when where which while
    who whom why will with within without would you your yours we us team teams work working
    role join looking company job jobs candidate experience years year ability strong skills
    knowledge including well new etc great good help like make making based across part
    position opportunity environment within offer benefits salary please apply application
    avec dans pour par sur une des les est sont nous vous votre vos notre nos aux ses leur
    leurs plus tres tout tous toute toutes cette ces etre avoir fait faire entre chez sans
    poste equipe experience annees mission missions profil entreprise
    """
STOPWORDS = frozenset(_STOPWORDS_TEXT.split())


def keywords(text: str, limit: int = 40) -> tuple[str, ...]:
    """The most frequent meaningful words (5+ letters, stopwords removed), crudely stemmed."""
    counts: dict[str, int] = {}
    for word in re.findall(r"[a-z]{5,}", fold(text)):
        if word in STOPWORDS:
            continue
        stem = word[:7]  # crude stemming: "deploying", "deployment" -> "deployi"/"deploym"
        counts[stem] = counts.get(stem, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return tuple(word for word, _ in ranked[:limit])


def stems(text: str) -> set[str]:
    return {w[:7] for w in re.findall(r"[a-z]{5,}", fold(text)) if w not in STOPWORDS}


def read_requirements(
    *,
    title: str,
    description: str,
    location: str | None = None,
    employment_type: str | None = None,
) -> Requirements:
    years = min_years(description)
    level, mandatory = degree_requirement(description)
    return Requirements(
        skills=skill_importance(description, title),
        min_years=years,
        degree_level=level,
        degree_mandatory=mandatory,
        languages=language_requirements(description),
        work_permit_required=bool(_PERMIT.search(fold(description))),
        contract=contract_of(title, employment_type, description),
        seniority=seniority_of(title, years),
        country=country_of(location),
        keywords=keywords(f"{title}\n{description}"),
    )
