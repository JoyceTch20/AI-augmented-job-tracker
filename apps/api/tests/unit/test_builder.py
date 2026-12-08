"""Builder building blocks: LaTeX escaping (fuzzed), templates, selection, the approval gate."""

import random
import re
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from careerpilot.builder.domain.content import CvContent, CvIdentity, Line, Template
from careerpilot.builder.domain.drafts import DocKind, DraftVersion, RenderStatus, ensure_approvable
from careerpilot.builder.domain.latex import escape, period
from careerpilot.builder.domain.pdfcheck import PdfFacts, check_pdf
from careerpilot.builder.domain.selection import Posting, build_cv, build_letter
from careerpilot.builder.domain.validation import IssueCode, numbers
from careerpilot.builder.infrastructure.render import render_cv, render_letter
from careerpilot.knowledge.domain.facts import FactKind
from careerpilot.knowledge.domain.profile import ProfileFields
from careerpilot.shared.errors import ConflictError
from tests.matching_golden import JOBS, PERSONAS, TODAY, fact

HOSTILE = [
    r"\input{/etc/passwd}",
    r"\write18{rm -rf /}",
    r"\immediate\write18{id}",
    r"\catcode`\@=11",
    "}{\\end{document}",
    "$x^2$ & 100% #1 _a_ ~b~ ^c^",
    "[optional] after item",
    "--- ligature -- test ?` !`",
    '<script>alert(1)</script> | "quoted"',
    "\u202eevil bidi\u200b zero width\x00null\x07bell",
    "\\\\ \\par \\newpage",
    "C:\\Users\\name\\file.tex",
    "Ünïcödé — “quotes” ‘single’ … €£¥ 日本語",  # noqa: RUF001
]

SPECIAL = set("\\{}$&#%_^~[]")


def unescaped_specials(tex: str) -> list[str]:
    """Characters that could still act as LaTeX syntax after escaping."""
    safe = re.sub(
        r"\\textbackslash\{\}|\\textasciicircum\{\}|\\textasciitilde\{\}|\\textless\{\}|"
        r"\\textgreater\{\}|\\textbar\{\}|\{\\textquotedbl\}|\\[{}$&#%_]|\{\[\}|\{\]\}|-\{\}|\{`\}",
        "",
        tex,
    )
    return [ch for ch in safe if ch in SPECIAL]


@pytest.mark.parametrize("text", HOSTILE)
def test_escape_neutralises_hostile_text(text: str) -> None:
    out = escape(text)
    assert unescaped_specials(out) == []
    assert "\n" not in out and "\x00" not in out and "\u202e" not in out


def test_escape_fuzz() -> None:
    rng = random.Random(20261208)  # noqa: S311 - deterministic fuzzing, not security
    alphabet = "\\{}$&#%_^~[]<>|\"`'-–—\n\t ab1é€\u200b\u202e\x00"  # noqa: RUF001
    for _ in range(5000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        out = escape(text)
        assert unescaped_specials(out) == [], (text, out)


def test_escape_keeps_ordinary_text() -> None:
    assert escape("Data Engineer — Paris") == "Data Engineer — Paris"
    assert escape("C++ & C#") == r"C++ \& C\#"
    assert escape(None) == ""


def _hostile_cv() -> CvContent:
    p = PERSONAS["data"]
    job = JOBS["senior_data_paris"]
    profile = p.profile.model_copy(update={"last_name": HOSTILE[0], "headline": HOSTILE[5]})
    cv = build_cv(p.facts, profile, Posting(job.title, job.company, job.description, job.location))
    cv.experiences[0].bullets[0].text = HOSTILE[1] + " " + HOSTILE[4]
    cv.experiences[0].company = HOSTILE[6]
    return cv


@pytest.mark.parametrize("template", list(Template))
def test_templates_print_hostile_values_only_as_text(template: Template) -> None:
    cv = _hostile_cv().model_copy(update={"template": template})
    tex = render_cv(cv)
    body = tex.split(r"\begin{document}", 1)[1]
    for bad in (r"\input{", r"\write18", r"\end{document}}", r"\item [optional"):
        assert bad not in body.replace(r"\end{document}" + "\n", "")
    assert body.count(r"\end{document}") == 1
    assert r"\textbackslash{}input\{/etc/passwd\}" in body


def test_letter_template_escapes_too() -> None:
    p = PERSONAS["data"]
    job = JOBS["senior_data_paris"]
    posting = Posting(r"Data \input{x} Engineer", "Acme & Co", job.description)
    cv = build_cv(p.facts, p.profile, posting)
    tex = render_letter(build_letter(cv, p.facts, posting, TODAY))
    assert r"\input{x}" not in tex and r"Acme \& Co" in tex


def test_period_labels() -> None:
    assert period("2021-03", None, "en") == "Mar 2021 – present"  # noqa: RUF001
    assert period("2021-03", "2023-01", "fr") == "mars 2021 – janv. 2023"  # noqa: RUF001
    assert period(None, None, "en") == ""
    assert period("2019-09", None, "en", ongoing=False) == "Sep 2019"


def test_numbers_reading() -> None:
    assert numbers("Cut costs by 30% for 1,500 users in 2,5 days") == {"30", "1500", "2.5"}
    assert numbers("eight years, cinq ans, a dozen") == {"8", "5", "12"}
    assert numbers("one result from un poste") == set()
    # Compounds are read whole, not skipped.
    assert numbers("twenty-five clients, vingt-cinq ans, vingt-et-un, dix-huit") == {
        "25",
        "21",
        "18",
    }
    assert numbers("a five-year plan, a one-off fix") == {"5"}


# ----- selection -----------------------------------------------------------------------------


def test_selection_orders_by_relevance_and_keeps_the_latest_job() -> None:
    old = fact(
        FactKind.EXPERIENCE, company="Old", title="Barista", start_ym="2010-01", end_ym="2011-01"
    )
    data = fact(
        FactKind.EXPERIENCE,
        company="Acme",
        title="Data Engineer",
        start_ym="2018-01",
        end_ym="2022-01",
    )
    latest = fact(FactKind.EXPERIENCE, company="Now", title="Teacher", start_ym="2023-01")
    facts = [
        old,
        data,
        latest,
        fact(FactKind.ACHIEVEMENT, experience_id=str(data.id), text="Organised team lunches"),
        fact(
            FactKind.ACHIEVEMENT,
            experience_id=str(data.id),
            text="Built Airflow pipelines in Python",
        ),
        fact(FactKind.ACHIEVEMENT, experience_id=str(data.id), text="Moved SQL reports to dbt"),
        *[
            fact(
                FactKind.EXPERIENCE,
                company=f"C{i}",
                title="Clerk",
                start_ym=f"200{i}-01",
                end_ym=f"200{i}-06",
            )
            for i in range(5)
        ],
    ]
    posting = Posting("Data Engineer", "X", "We need Python, Airflow, SQL and dbt.")
    cv = build_cv(facts, ProfileFields(first_name="A"), posting, max_pages=1)
    companies = [e.company for e in cv.experiences]
    assert companies[0] == "Now"  # the latest job is always kept, and the list stays dated
    assert "Acme" in companies and len(companies) == 4
    acme = next(e for e in cv.experiences if e.company == "Acme")
    # Two bullets for a job that is not first; the relevant ones, in their original order.
    assert [b.text for b in acme.bullets] == [
        "Built Airflow pipelines in Python",
        "Moved SQL reports to dbt",
    ]


def test_letter_quotes_results_only_from_achievements() -> None:
    a = fact(
        FactKind.EXPERIENCE,
        company="Acme",
        title="Backend engineer",
        start_ym="2022-01",
        description="Skills: Python, PostgreSQL, Docker.\nLed migration: from the monolith to services.",
    )
    b = fact(FactKind.EXPERIENCE, company="Beta", title="Mentor", start_ym="2023-01")
    facts = [
        a,
        b,
        fact(FactKind.ACHIEVEMENT, experience_id=str(b.id), text="Stack: Go, Kafka"),
        fact(FactKind.ACHIEVEMENT, experience_id=str(b.id), text="Coached 5 juniors"),
    ]
    posting = Posting("Backend Engineer", "X", "We need Python.")
    cv = build_cv(facts, ProfileFields(first_name="A"), posting)
    acme = next(e for e in cv.experiences if e.company == "Acme")
    # A labelled list is not something that was done; a sentence with a colon still is.
    assert [x.text for x in acme.bullets] == ["Led migration: from the monolith to services."]
    text = " ".join(
        line.text for p in build_letter(cv, facts, posting, TODAY).paragraphs for line in p
    )
    assert "Skills:" not in text and "Stack:" not in text and "from the monolith" not in text
    assert "One result from this role: Coached 5 juniors." in text
    # Two current jobs: the second is "also", not a second "currently".
    assert text.count("I currently work as") == 1 and "I also work as" in text


def test_skills_relevant_to_the_job_come_first() -> None:
    facts = [
        fact(FactKind.SKILL, name=n, proficiency=p)
        for n, p in (("Excel", 5), ("postgres", 3), ("Python", 2))
    ]
    cv = build_cv(
        facts, ProfileFields(first_name="A"), Posting("Dev", "X", "Python and SQL required")
    )
    assert [g.label for g in cv.skills] == ["Relevant to this role", "Other skills"]
    assert [s.name for s in cv.skills[0].skills] == ["Python", "postgres"]  # SQL via PostgreSQL
    assert [s.name for s in cv.skills[1].skills] == ["Excel"]


# ----- approval gate and PDF checks -----------------------------------------------------------


def _version(**over: object) -> DraftVersion:
    base = DraftVersion(
        id=uuid4(),
        user_id=uuid4(),
        draft_id=uuid4(),
        kind=DocKind.CV,
        number=1,
        content={},
        content_sha256="a" * 64,
        validation={"errors": 0, "warnings": 0, "issues": []},
        created_at=datetime.now(UTC),
        render_status=RenderStatus.READY,
    )
    for k, v in over.items():
        setattr(base, k, v)
    return base


@pytest.mark.parametrize(
    ("over", "sha", "ack", "code"),
    [
        ({}, "b" * 64, False, "VERSION_CHANGED"),
        ({"render_status": RenderStatus.PENDING}, "a" * 64, False, "NOT_RENDERED"),
        ({"validation": {"errors": 1, "warnings": 0}}, "a" * 64, True, "HAS_ERRORS"),
        ({"pdf_checks": [{"severity": "error"}]}, "a" * 64, True, "HAS_ERRORS"),
        (
            {"validation": {"errors": 0, "warnings": 2}},
            "a" * 64,
            False,
            "WARNINGS_NOT_ACKNOWLEDGED",
        ),
    ],
)
def test_approval_gate_refuses(over: dict[str, object], sha: str, ack: bool, code: str) -> None:
    with pytest.raises(ConflictError) as info:
        ensure_approvable(_version(**over), sha, ack)
    assert info.value.code == code


def test_approval_gate_accepts_acknowledged_warnings() -> None:
    v = _version(validation={"errors": 0, "warnings": 2})
    assert ensure_approvable(v, "a" * 64, True) is v


def test_pdf_checks() -> None:
    cv = CvContent(identity=CvIdentity(name="Dana Martin"), summary=Line(text="x"))
    ok = check_pdf(cv, PdfFacts(1, "DANA MARTIN", ""), 1)
    assert ok == []
    issues = check_pdf(cv, PdfFacts(2, "nothing", "Missing character: There is no ☃ in font"), 1)
    assert {i.code for i in issues} == {
        IssueCode.TOO_LONG,
        IssueCode.MISSING_FROM_PDF,
        IssueCode.MISSING_GLYPHS,
    }
