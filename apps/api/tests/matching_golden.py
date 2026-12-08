"""The matching golden set: 5 profiles, 20 (profile, job) pairs, expected score ranges.

The ranges were written from a recruiter's reading of each pair *before* the engine was run;
each case says why. A change to the engine that moves a pair out of its range is a change in
behaviour to look at, not a number to update blindly.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID, uuid4

from careerpilot.knowledge.domain.facts import USER_ORIGIN, Fact, FactKind, parse_fields
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields

TODAY = date(2026, 12, 8)
_NOW = datetime(2026, 12, 8, tzinfo=UTC)
USER = UUID(int=1)


def fact(kind: FactKind, **data: Any) -> Fact:
    return Fact(uuid4(), USER, kind, parse_fields(kind, data), USER_ORIGIN, _NOW, _NOW)


def skills(*names: str) -> list[Fact]:
    return [fact(FactKind.SKILL, name=n) for n in names]


@dataclass
class Persona:
    facts: list[Fact]
    profile: ProfileFields
    prefs: PreferenceFields


def _data_engineer() -> Persona:
    job = fact(
        FactKind.EXPERIENCE,
        company="Acme",
        title="Data Engineer",
        start_ym="2021-01",
        end_ym="2024-12",
        description="Built ETL pipelines with Airflow and dbt on Snowflake. Python and SQL "
        "every day; deployed services with Docker; modelled warehouse data for analysts.",
    )
    return Persona(
        [
            job,
            fact(
                FactKind.ACHIEVEMENT,
                experience_id=str(job.id),
                text="Cut pipeline costs by 30% by rewriting Airflow DAGs",
            ),
            fact(
                FactKind.EXPERIENCE,
                company="Initech",
                title="Junior Data Analyst",
                start_ym="2019-09",
                end_ym="2020-12",
                description="SQL reporting and dashboards for the finance team.",
            ),
            *skills("Python", "SQL", "Airflow", "dbt", "PostgreSQL", "Docker"),
            fact(
                FactKind.EDUCATION,
                institution="Université Paris-Saclay",
                degree="Master in Computer Science",
            ),
            fact(FactKind.LANGUAGE, language="fr", level="native"),
            fact(FactKind.LANGUAGE, language="en", level="C1"),
        ],
        ProfileFields(first_name="Dana", city="Paris", work_authorized_countries=["FR"]),
        PreferenceFields(
            target_titles=["Data Engineer"],
            seniority=["mid", "senior"],
            contract_types=["cdi"],
            remote_policy="hybrid",
            locations=[{"label": "Paris"}],
            industries=["fintech"],
            excluded_companies=["Umbrella Corp"],
        ),
    )


def _frontend() -> Persona:
    return Persona(
        [
            fact(
                FactKind.EXPERIENCE,
                company="Globex",
                title="Frontend Developer",
                start_ym="2024-09",
                description="React and TypeScript single-page apps; design system in CSS "
                "with Figma handoff; accessibility fixes.",
            ),
            *skills("React", "TypeScript", "CSS", "HTML", "Figma", "Git"),
            fact(FactKind.EDUCATION, institution="IUT Lyon", degree="Licence professionnelle"),
            fact(FactKind.LANGUAGE, language="fr", level="native"),
            fact(FactKind.LANGUAGE, language="en", level="B2"),
        ],
        ProfileFields(first_name="Fred", city="Lyon", work_authorized_countries=["FR"]),
        PreferenceFields(
            target_titles=["Frontend Developer"],
            seniority=["junior", "mid"],
            contract_types=["cdi"],
            remote_policy="any",
            locations=[{"label": "Lyon"}],
        ),
    )


def _ml_graduate() -> Persona:
    return Persona(
        [
            fact(
                FactKind.EXPERIENCE,
                company="LabCo",
                title="Machine Learning Intern",
                employment_type="internship",
                start_ym="2026-01",
                end_ym="2026-06",
                description="Trained image classifiers with PyTorch; evaluation in pandas.",
            ),
            fact(
                FactKind.PROJECT,
                name="Fraud detection",
                description="Gradient boosting with scikit-learn and pandas on 1M rows.",
            ),
            fact(
                FactKind.PROJECT,
                name="Paper reproduction",
                description="Reproduced a computer vision paper in PyTorch.",
            ),
            *skills("Python", "PyTorch", "scikit-learn", "pandas", "NumPy", "Git"),
            fact(
                FactKind.EDUCATION,
                institution="Sorbonne Université",
                degree="Master Mathématiques appliquées",
            ),
            fact(FactKind.LANGUAGE, language="en", level="C1"),
            fact(FactKind.LANGUAGE, language="fr", level="native"),
        ],
        ProfileFields(first_name="Mia", city="Paris", work_authorized_countries=["FR"]),
        PreferenceFields(
            target_titles=["Machine Learning", "Data Scientist"],
            seniority=["intern", "junior"],
            contract_types=["internship", "cdi"],
            locations=[{"label": "Paris"}],
        ),
    )


def _marketer() -> Persona:
    return Persona(
        [
            fact(
                FactKind.EXPERIENCE,
                company="Shopz",
                title="Marketing Manager",
                start_ym="2019-03",
                description="Led SEO and SEA, content marketing and social media for an "
                "e-commerce brand; HubSpot campaigns; managed a team of four.",
            ),
            *skills("SEO", "SEA", "Content marketing", "HubSpot", "Social media", "Excel"),
            fact(FactKind.EDUCATION, institution="KEDGE", degree="Master Marketing (bac+5)"),
            fact(FactKind.LANGUAGE, language="fr", level="native"),
            fact(FactKind.LANGUAGE, language="en", level="C1"),
        ],
        ProfileFields(first_name="Max", city="Bordeaux", work_authorized_countries=["FR"]),
        PreferenceFields(
            target_titles=["Marketing", "SEO"],
            seniority=["senior", "lead"],
            contract_types=["cdi"],
            locations=[{"label": "Bordeaux"}],
            industries=["e-commerce"],
        ),
    )


def _empty() -> Persona:
    return Persona([], ProfileFields(first_name="Eve"), PreferenceFields())


PERSONAS = {
    "data": _data_engineer(),
    "frontend": _frontend(),
    "ml": _ml_graduate(),
    "marketer": _marketer(),
    "empty": _empty(),
}


@dataclass(frozen=True)
class Job:
    title: str
    company: str
    description: str
    location: str | None = None
    remote: str = "unknown"
    employment_type: str | None = None


JOBS: dict[str, Job] = {
    "senior_data_paris": Job(
        "Senior Data Engineer (H/F)",
        "Fintechly",
        """About the role
Join our fintech data platform team.

Requirements:
- 3+ years of experience as a data engineer
- Strong Python and SQL; experience with Airflow and dbt
- Master's degree in Computer Science or equivalent
- Fluent English

Nice to have:
- Kafka, Spark
CDI, hybrid in Paris.""",
        "Paris, France",
        "hybrid",
        "Full-time",
    ),
    "spark_scala_lyon": Job(
        "Data Engineer",
        "BigCo",
        """Requirements:
- Scala and Apache Spark in production
- Python
- 3 years of experience with distributed data processing
On site in Lyon, permanent contract.""",
        "Lyon, France",
        "onsite",
        "Full-time",
    ),
    "frontend_react_lyon": Job(
        "Frontend Developer",
        "Webly",
        """What you need:
- 2+ years of experience building React applications with TypeScript
- Solid CSS and HTML; accessibility awareness
- Git and code review
Nice to have: Next.js
CDI in Lyon.""",
        "Lyon, France",
        "hybrid",
        "Full-time",
    ),
    "java_berlin": Job(
        "Senior Backend Engineer",
        "Berliner GmbH",
        """Your profile:
- 5+ years of experience in Java and Spring Boot
- Kafka and microservices
- Fluent German required
Office in Berlin.""",
        "Berlin, Germany",
        "onsite",
        "Full-time",
    ),
    "ml_intern_paris": Job(
        "Machine Learning Intern",
        "VisionAI",
        """Internship (6 months) in Paris.
You have:
- Python, PyTorch, scikit-learn
- Student in a Master's programme
- Good English""",
        "Paris",
        "onsite",
        "Internship",
    ),
    "seo_bordeaux": Job(
        "SEO & Content Marketing Manager",
        "Shoply",
        """Requirements:
- 5+ years of experience in SEO and content marketing for e-commerce
- Google Ads, HubSpot
- Fluent English
CDI in Bordeaux.""",
        "Bordeaux, France",
        "hybrid",
        "Full-time",
    ),
    "analytics_paris": Job(
        "Analytics Engineer",
        "Retailr",
        """Requirements:
- SQL and dbt
- Looker
Nice to have: Python
2+ years of experience. CDI, Paris.""",
        "Paris, France",
        "hybrid",
        "Full-time",
    ),
    "devops_remote": Job(
        "DevOps Engineer",
        "Cloudy",
        """Requirements:
- Kubernetes, Terraform and AWS
- 4+ years of experience running production infrastructure
- Linux
Fully remote, CDI.""",
        None,
        "remote",
        "Full-time",
    ),
    "barista": Job(
        "Barista",
        "Café Central",
        "Prepare coffee and serve customers with a smile. Weekend shifts.",
        "Paris",
        "onsite",
        "Part-time",
    ),
    "remote_data": Job(
        "Data Engineer",
        "Remotely",
        """Requirements:
- Python, SQL, Snowflake
- 3+ years of experience
Remote, permanent.""",
        None,
        "remote",
        "Full-time",
    ),
    "data_cdd_paris": Job(
        "Data Engineer - CDD 12 mois",
        "PublicData",
        """Requirements:
- Python, SQL and Airflow
- 2 years of experience
Contrat CDD, Paris.""",
        "Paris",
        "onsite",
        "CDD",
    ),
    "excluded_company": Job(
        "Data Engineer",
        "Umbrella Corp",
        """Requirements:
- Python, SQL, Airflow, dbt
- 3+ years of experience
CDI, Paris.""",
        "Paris",
        "hybrid",
        "Full-time",
    ),
    "phd_scientist": Job(
        "Research Data Scientist",
        "DeepLab",
        """Requirements:
- PhD in statistics or machine learning required
- R and Python, strong statistics
- 3+ years of research experience
Paris.""",
        "Paris",
        "onsite",
        "Full-time",
    ),
    "frontend_c1_english": Job(
        "Frontend Developer",
        "GlobalApp",
        """Requirements:
- React, TypeScript, CSS
- English C1 required: the whole team works in English
- 2+ years of experience
Lyon, CDI.""",
        "Lyon",
        "hybrid",
        "Full-time",
    ),
    "lead_frontend": Job(
        "Lead Frontend Engineer",
        "Scaleup",
        """Requirements:
- 8+ years of experience in frontend engineering
- React, TypeScript, Next.js, GraphQL
- Experience leading a team
Lyon, CDI.""",
        "Lyon",
        "hybrid",
        "Full-time",
    ),
    "seo_fr": Job(
        "Responsable SEO H/F",
        "MaisonDéco",
        """Vos missions :
- Piloter la stratégie de référencement naturel (SEO) et le SEA
- Marketing de contenu et réseaux sociaux
Profil recherché :
- 5 ans d'expérience minimum en e-commerce
- Anglais courant
CDI basé à Bordeaux.""",
        "Bordeaux",
        "onsite",
        "CDI",
    ),
    "ml_engineer_k8s": Job(
        "Machine Learning Engineer",
        "ScaleML",
        """Requirements:
- 3+ years of experience deploying models
- Python, PyTorch
- Kubernetes and Docker in production
Paris, CDI.""",
        "Paris",
        "hybrid",
        "Full-time",
    ),
    "junior_vue": Job(
        "Junior Frontend Developer",
        "SmallShop",
        """You have:
- JavaScript, Vue.js and CSS
- A first experience or strong projects
CDI, Lyon.""",
        "Lyon",
        "onsite",
        "Full-time",
    ),
}


@dataclass(frozen=True)
class Case:
    persona: str
    job: str
    low: int | None  # expected score range, inclusive; None: no score expected
    high: int | None
    why: str
    skills: dict[str, str] = field(default_factory=dict)  # requirement -> expected status
    flags: tuple[str, ...] = ()  # eligibility codes expected
    max_confidence: float | None = None


CASES: list[Case] = [
    Case(
        "data",
        "senior_data_paris",
        75,
        100,
        "Every required skill, more years than asked, the right degree, city, contract and "
        "level: a strong fit; only the nice-to-have Kafka and Spark are missing.",
        {"Python": "matched", "Airflow": "matched", "Kafka": "missing"},
    ),
    Case(
        "data",
        "spark_scala_lyon",
        35,
        65,
        "Python and the years fit, but Spark is missing, Scala is only another language, "
        "and the job is in Lyon while the user wants Paris.",
        {"Scala": "transferable", "Apache Spark": "missing", "Python": "matched"},
    ),
    Case(
        "frontend",
        "frontend_react_lyon",
        75,
        100,
        "The exact stack, enough years, Lyon, permanent: a strong fit.",
        # Next.js was first expected "missing"; for a React developer "transferable" (same
        # family, built on React) is the better reading.
        {"React": "matched", "TypeScript": "matched", "Next.js": "transferable"},
    ),
    Case(
        "data",
        "java_berlin",
        0,
        35,
        "Wrong language stack, Berlin, and German required: a poor fit.",
        {"Java": "transferable", "Spring": "missing"},
        ("work_permit", "language"),
    ),
    Case(
        "ml",
        "ml_intern_paris",
        75,
        100,
        "Internship asking exactly for the graduate's tools, in Paris: a strong fit.",
        {"PyTorch": "matched", "scikit-learn": "matched"},
    ),
    Case(
        "marketer",
        "ml_intern_paris",
        0,
        30,
        "A marketer for an ML internship: nothing in common but the city's country.",
        {"PyTorch": "missing"},
    ),
    Case(
        "marketer",
        "seo_bordeaux",
        75,
        100,
        "SEO, content and HubSpot with years to spare, in Bordeaux: a strong fit.",
        {"SEO": "matched", "SEA": "matched", "HubSpot": "matched"},
    ),
    Case(
        "frontend", "seo_bordeaux", 0, 30, "A developer for a marketing role elsewhere: a poor fit."
    ),
    Case(
        "data",
        "analytics_paris",
        55,
        90,
        "SQL and dbt match and Python is a bonus; Looker is missing. A good but incomplete fit.",
        {"Looker": "missing", "dbt": "matched"},
    ),
    Case(
        "data",
        "devops_remote",
        15,
        50,
        "Some overlap (Docker and Linux-adjacent work) but Kubernetes, Terraform and AWS are "
        "missing; remote suits a hybrid seeker.",
        {"Kubernetes": "transferable", "Terraform": "missing"},
    ),
    Case(
        "data",
        "barista",
        None,
        None,
        "Nothing to compare on skills, experience or education: the city alone does not "
        "make a fit, so there is no score. (First run: 48 from location alone, which led "
        "to the rule that logistics cannot make a score by themselves.)",
        max_confidence=0.5,
    ),
    Case(
        "empty",
        "senior_data_paris",
        None,
        None,
        "An empty profile gets no score, only an invitation to fill it in.",
    ),
    Case(
        "data",
        "remote_data",
        70,
        100,
        "Python, SQL and Snowflake (shown in experience), enough years, remote: strong.",
    ),
    Case(
        "data",
        "data_cdd_paris",
        55,
        90,
        "Skills and city fit, but a fixed-term contract when a permanent one is wanted: "
        "good, a little lower than a CDI.",
    ),
    Case(
        "data",
        "excluded_company",
        50,
        100,
        "Excluded companies stay visible (FR-03.5) with a flag; the skills still fit.",
        flags=("excluded_company",),
    ),
    Case(
        "data",
        "phd_scientist",
        20,
        60,
        "Python fits, R is another language, statistics is missing, and a PhD is required "
        "(the user has a Master).",
        {"R": "transferable", "Statistics": "missing"},
        ("degree",),
    ),
    Case(
        "frontend",
        "frontend_c1_english",
        65,
        100,
        "Skills fit; English C1 is asked and the user has B2: a good fit with a flag.",
        flags=("language",),
    ),
    Case(
        "frontend",
        "lead_frontend",
        25,
        60,
        "Part of the stack, but a lead role asking for 8+ years from a 2-year junior.",
        {"GraphQL": "missing", "Next.js": "transferable"},
    ),
    Case(
        "marketer",
        "seo_fr",
        75,
        100,
        "The same role, written in French: SEO, SEA, content, social media, Bordeaux.",
        {"SEO": "matched", "Content marketing": "matched"},
    ),
    Case(
        "frontend",
        "junior_vue",
        55,
        90,
        "A junior role in Lyon; JavaScript (implied by TypeScript) and CSS match, Vue is "
        "close to React.",
        {"Vue.js": "transferable", "JavaScript": "matched"},
    ),
]
