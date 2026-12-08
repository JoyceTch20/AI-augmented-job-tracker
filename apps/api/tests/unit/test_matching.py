"""Matching building blocks: skill detection, requirement reading, the candidate, scoring rules."""

from dataclasses import replace
from datetime import date

import pytest

from careerpilot.knowledge.domain.facts import FactKind, Origin, Provenance
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields
from careerpilot.matching.domain.candidate import build_candidate
from careerpilot.matching.domain.requirements import (
    Contract,
    Importance,
    Seniority,
    country_of,
    degree_level,
    degree_requirement,
    language_requirements,
    min_years,
    read_requirements,
)
from careerpilot.matching.domain.scoring import PostingView, compute_match
from careerpilot.matching.domain.skills import canonical, find_skills, with_implied
from tests.matching_golden import TODAY, fact, skills


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Python, FastAPI and PostgreSQL", {"Python", "FastAPI", "PostgreSQL"}),
        ("C++ and C# welcome; .NET a plus", {"C++", "C#", ".NET"}),
        ("Node.js with React/TypeScript", {"Node.js", "React", "TypeScript"}),
        ("CI/CD with GitHub Actions on k8s", {"CI/CD", "GitHub Actions", "Git", "Kubernetes"}),
        ("Spring Boot services", {"Spring"}),
        ("Gestion de projet et référencement naturel", {"Project management", "SEO"}),
    ],
)
def test_skills_are_found(text: str, expected: set[str]) -> None:
    assert find_skills(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "You excel at communication.",  # not Excel
        "Go to our website and apply.",  # not Go
        "Our R&D team in Lyon.",  # not R
        "Un tableau de bord clair.",  # not Tableau
        "The rest of the team is remote.",  # not REST
        "Une vue d'ensemble du produit.",  # not Vue.js
        "Express your ideas freely.",  # not Express.js
        "Spring 2027 start date.",  # not Spring
    ],
)
def test_ordinary_words_are_not_skills(text: str) -> None:
    assert find_skills(text) == set()


def test_case_sensitive_names_are_found_when_meant() -> None:
    assert find_skills("Backend in Go and R for statistics; reports in Excel and Tableau") >= {
        "Go",
        "R",
        "Excel",
        "Tableau",
    }


def test_user_typed_names_are_canonical() -> None:
    assert canonical("postgres") == "PostgreSQL"
    assert canonical("excel") == "Excel"  # a whole name is unambiguous
    assert canonical("react native") == "React Native"
    assert canonical("Leadership") is None
    assert with_implied({"Next.js"}) == {"Next.js", "React", "JavaScript"}


def test_skill_importance_follows_nice_to_have_sections() -> None:
    req = read_requirements(
        title="Data Engineer",
        description="Requirements:\n- Python and SQL\nNice to have:\n- Kafka\n- Spark\n"
        "Responsibilities:\n- Run Airflow\nDocker is a plus",
    )
    assert req.skills == {
        "Python": Importance.REQUIRED,
        "SQL": Importance.REQUIRED,
        "Kafka": Importance.PREFERRED,
        "Apache Spark": Importance.PREFERRED,
        "Airflow": Importance.REQUIRED,  # a new required section ends "nice to have"
        "Docker": Importance.PREFERRED,  # "a plus" on its own line
    }


def test_a_skill_required_anywhere_is_required() -> None:
    req = read_requirements(
        title="Python Developer", description="Nice to have: Python 3.12 experience"
    )
    assert req.skills["Python"] is Importance.REQUIRED  # named in the title


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("3+ years of experience in data", 3),
        ("At least 5 years of professional experience", 5),
        ("2-4 years experience", 2),
        ("5 ans d'expérience minimum", 5),
        ("We are 10 years old and growing", None),  # not about experience
        ("Python 3 and 2 teams", None),
    ],
)
def test_years(text: str, years: int | None) -> None:
    assert min_years(text) == years


def test_degrees() -> None:
    assert degree_level("Master in Computer Science") == 5
    assert degree_level("Licence professionnelle") == 3
    assert degree_level("PhD, Physics") == 8
    assert degree_level("Bac+2 BTS SIO") == 2
    assert degree_requirement("Bachelor's or Master's degree in CS") == (3, False)
    assert degree_requirement("PhD in statistics required") == (8, True)
    assert degree_requirement("We value curiosity") == (None, False)


def test_languages_per_clause() -> None:
    reqs = {r.language: r for r in language_requirements("- Fluent English; French is a plus")}
    assert reqs["en"].mandatory and reqs["en"].level == "C1"
    assert not reqs["fr"].mandatory
    assert language_requirements("This posting is in English.") == ()
    [fr] = language_requirements("Français courant exigé")
    assert (fr.language, fr.level, fr.mandatory) == ("fr", "C1", True)


def test_contract_seniority_country() -> None:
    req = read_requirements(
        title="Stagiaire Data (H/F)", description="Stage de 6 mois", location="Lyon"
    )
    assert (req.contract, req.seniority, req.country) == (
        Contract.INTERNSHIP,
        Seniority.INTERN,
        "FR",
    )
    assert read_requirements(title="Product Manager", description="CDI").seniority is None
    assert country_of("London, UK") == "GB"
    assert country_of("Somewhere") is None


def test_unconfirmed_facts_are_ignored() -> None:
    machine = Origin(Provenance.DOCUMENT_EXTRACTED, confidence=0.9)
    facts = [*skills("Python"), replace(fact(FactKind.SKILL, name="Kafka"), origin=machine)]
    candidate = build_candidate(facts, TODAY)
    assert set(candidate.skills) == {"Python"}
    assert candidate.facts_used == 1


def test_overlapping_jobs_are_not_counted_twice_and_internships_count_half() -> None:
    facts = [
        fact(FactKind.EXPERIENCE, company="A", title="Dev", start_ym="2020-01", end_ym="2021-12"),
        fact(FactKind.EXPERIENCE, company="B", title="Dev", start_ym="2021-01", end_ym="2021-12"),
        fact(
            FactKind.EXPERIENCE,
            company="C",
            title="Intern",
            employment_type="internship",
            start_ym="2019-01",
            end_ym="2019-12",
        ),
    ]
    assert build_candidate(facts, date(2026, 1, 1)).experience_months == 24 + 6


def test_eligibility_never_changes_the_score() -> None:
    req = read_requirements(
        title="Data Engineer", description="Python and SQL. Fluent German required."
    )
    view = PostingView("Data Engineer", "Acme", "", "Paris", "onsite")
    cand = build_candidate(skills("Python", "SQL"), TODAY)
    with_german = compute_match(view, req, cand, ProfileFields(), PreferenceFields())
    without = compute_match(
        view, replace(req, languages=()), cand, ProfileFields(), PreferenceFields()
    )
    assert with_german.eligibility and not without.eligibility
    assert with_german.score == without.score


def test_missing_data_lowers_confidence_not_score() -> None:
    req = read_requirements(title="Data Engineer", description="Python and SQL")
    view = PostingView("Data Engineer", "Acme", "", None, "unknown")
    cand = build_candidate(skills("Python", "SQL"), TODAY)
    thin = compute_match(view, req, cand, ProfileFields(), PreferenceFields())
    assert thin.score == 100  # everything that can be compared matches
    assert thin.confidence < 0.5
    assert "location" in [u.lower() for u in thin.unknown]


def test_presets_weigh_dimensions_differently() -> None:
    req = read_requirements(
        title="Data Engineer", description="Python, Kafka, Spark. CDI.", location="Berlin"
    )
    view = PostingView("Data Engineer", "Acme", "", "Berlin", "onsite")
    cand = build_candidate(skills("Python", "Kafka", "Apache Spark"), TODAY)
    prefs = PreferenceFields(contract_types=["cdd"], locations=[{"label": "Paris"}])
    scores = {
        preset: compute_match(view, req, cand, ProfileFields(), prefs, preset).score
        for preset in ("skills_first", "balanced", "preferences_first")
    }
    assert scores["skills_first"] > scores["balanced"] > scores["preferences_first"]
    unknown = compute_match(view, req, cand, ProfileFields(), prefs, "nonsense")
    assert unknown.preset == "balanced"
