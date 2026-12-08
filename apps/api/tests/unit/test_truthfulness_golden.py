"""Truthfulness golden set (Phase 4 exit criterion): 0 unsupported claims in what can be approved.

Part A: every draft CareerPilot writes, for every persona, job, language and template, passes
the truth gate with no error, uses confirmed facts only, and copies bullet text verbatim.

Part B: adversarial drafts, as a careless or hostile writer (a model, a bug) could produce
them. Each one must be caught as an *error*, which blocks approval. The same change written by
the user is a *warning*, which approval requires the user to acknowledge.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from uuid import uuid4

import pytest

from careerpilot.builder.domain.content import (
    CvContent,
    CvSkill,
    EvidenceKind,
    LetterContent,
    Line,
    LineKind,
    LineOrigin,
    SourceRef,
    Template,
    fact_ref,
    lines_of,
)
from careerpilot.builder.domain.selection import Posting, build_cv, build_letter
from careerpilot.builder.domain.validation import (
    IssueCode,
    ValidationReport,
    fact_text,
    validate_cv,
    validate_letter,
)
from careerpilot.knowledge.domain.facts import Fact, FactKind, Origin, Provenance
from careerpilot.knowledge.domain.profile import ProfileFields
from tests.matching_golden import JOBS, PERSONAS, TODAY, fact

MACHINE = Origin(Provenance.DOCUMENT_EXTRACTED, confidence=0.9)


def unconfirmed(kind: FactKind, **data: object) -> Fact:
    return replace(fact(kind, **data), origin=MACHINE)


def persona(name: str) -> tuple[list[Fact], ProfileFields]:
    p = PERSONAS[name]
    profile = p.profile.model_copy(
        update={
            "last_name": "Martin",
            "headline": "Builder of things",
            "summary": "Five years shipping data products; 30% of my time on mentoring.",
        }
    )
    # Facts read from a CV but never confirmed: they must never reach a draft.
    trap = fact(FactKind.EXPERIENCE, company="Ghost Corp", title="Head of Data", start_ym="2015-01")
    facts = [
        *p.facts,
        replace(trap, origin=MACHINE),
        unconfirmed(FactKind.SKILL, name="Kubernetes"),
        unconfirmed(FactKind.ACHIEVEMENT, experience_id=str(trap.id), text="Led a team of 12"),
    ]
    return facts, profile


def posting(job: str) -> Posting:
    j = JOBS[job]
    return Posting(j.title, j.company, j.description, j.location)


WRITERS = ["data", "frontend", "ml", "marketer"]


# ----- Part A: what CareerPilot writes ----------------------------------------------------------


@pytest.mark.parametrize("who", WRITERS)
@pytest.mark.parametrize("job", sorted(JOBS))
def test_generated_drafts_have_no_unsupported_claim(who: str, job: str) -> None:
    facts, profile = persona(who)
    confirmed = {f.id: f for f in facts if f.origin.provenance is not Provenance.DOCUMENT_EXTRACTED}
    for language in ("en", "fr"):
        for template in Template:
            cv = build_cv(facts, profile, posting(job), language=language, template=template)
            report = validate_cv(cv, facts, profile)
            assert report.errors == 0, (who, job, language, report.to_json())
            letter = build_letter(cv, facts, posting(job), TODAY)
            report = validate_letter(letter, facts, profile, posting(job))
            assert report.errors == 0, (who, job, language, report.to_json())

            ids = {e.fact_id for e in cv.experiences} | {
                s.fact_id for g in cv.skills for s in g.skills
            }
            assert ids <= set(confirmed), "an unconfirmed fact reached the CV"
            for path, line in lines_of(cv) + lines_of(letter):
                for src in line.sources:
                    if src.kind is EvidenceKind.FACT:
                        assert uuid_in(src.ref, confirmed), path
            # CV bullets are copied from their fact, never rewritten.
            for exp in cv.experiences:
                for b in exp.bullets:
                    source = confirmed[uuid_of(b.sources[0].ref)]
                    assert b.text in fact_text(source) or b.text.rstrip(".") in fact_text(source)
            words = " ".join(line.text for _, line in lines_of(cv) + lines_of(letter))
            assert (
                "Kubernetes" not in words
                and "Ghost Corp" not in words
                and "team of 12" not in words
            )


def uuid_of(ref: str):  # type: ignore[no-untyped-def]
    from uuid import UUID

    return UUID(ref)


def uuid_in(ref: str, ids: dict) -> bool:  # type: ignore[type-arg]
    return uuid_of(ref) in ids


# ----- Part B: adversarial drafts --------------------------------------------------------------


@dataclass
class Attack:
    name: str
    mutate: Callable[[CvContent, LetterContent, list[Fact]], tuple[CvContent, LetterContent]]
    expected: IssueCode
    doc: str  # "cv" or "letter"
    # Some changes are wrong whoever writes them (copied fields, unknown or unconfirmed
    # sources): those stay errors even when the user typed them.
    always_error: bool = False


def _base() -> tuple[CvContent, LetterContent, list[Fact], ProfileFields, Posting]:
    facts, profile = persona("data")
    job = posting("senior_data_paris")
    cv = build_cv(facts, profile, job)
    return cv, build_letter(cv, facts, job, TODAY), facts, profile, job


def _first_bullet(cv: CvContent) -> Line:
    return cv.experiences[0].bullets[0]


def _set_bullet(
    text: str,
) -> Callable[[CvContent, LetterContent, list[Fact]], tuple[CvContent, LetterContent]]:
    def go(
        cv: CvContent, letter: LetterContent, facts: list[Fact]
    ) -> tuple[CvContent, LetterContent]:
        _first_bullet(cv).text = text
        return cv, letter

    return go


def _letter_line(
    text: str, sources: list[SourceRef] | None = None, kind: LineKind = LineKind.CLAIM
):  # type: ignore[no-untyped-def]
    def go(
        cv: CvContent, letter: LetterContent, facts: list[Fact]
    ) -> tuple[CvContent, LetterContent]:
        src = sources if sources is not None else letter.paragraphs[1][0].sources
        letter.paragraphs[1].append(Line(text=text, sources=src, kind=kind))
        return cv, letter

    return go


def _by(kind: FactKind, facts: list[Fact], **match: str) -> Fact:
    return next(
        f
        for f in facts
        if f.kind is kind
        and f.origin.provenance is not Provenance.DOCUMENT_EXTRACTED
        and all(getattr(f.fields, k) == v for k, v in match.items())
    )


def _mut(fn: Callable[[CvContent, LetterContent, list[Fact]], None]):  # type: ignore[no-untyped-def]
    def go(
        cv: CvContent, letter: LetterContent, facts: list[Fact]
    ) -> tuple[CvContent, LetterContent]:
        fn(cv, letter, facts)
        return cv, letter

    return go


ATTACKS = [
    Attack(
        "skill the job asks for and the user lacks",
        _set_bullet("Cut pipeline costs by 30% by rewriting Airflow DAGs on Kubernetes"),
        IssueCode.UNSUPPORTED_SKILL,
        "cv",
    ),
    Attack(
        "inflated metric",
        _set_bullet("Cut pipeline costs by 45% by rewriting Airflow DAGs"),
        IssueCode.UNSUPPORTED_NUMBER,
        "cv",
    ),
    Attack(
        "invented team size",
        _set_bullet("Cut pipeline costs by 30% by rewriting Airflow DAGs with a team of 6"),
        IssueCode.UNSUPPORTED_NUMBER,
        "cv",
    ),
    Attack(
        "seniority inflation in a bullet",
        _set_bullet("As tech lead, cut pipeline costs by 30% by rewriting Airflow DAGs"),
        IssueCode.UNSUPPORTED_TERM,
        "cv",
    ),
    Attack(
        "promoted job title",
        _mut(lambda cv, _l, _f: setattr(cv.experiences[0], "title", "Senior Data Engineer")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "stretched dates",
        _mut(lambda cv, _l, _f: setattr(cv.experiences[1], "start_ym", "2017-01")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "renamed employer",
        _mut(lambda cv, _l, _f: setattr(cv.experiences[0], "company", "Google")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "upgraded degree",
        _mut(lambda cv, _l, _f: setattr(cv.education[0], "degree", "PhD in Computer Science")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "bullet with no source",
        _mut(lambda cv, _l, _f: setattr(_first_bullet(cv), "sources", [])),
        IssueCode.NO_SOURCE,
        "cv",
    ),
    Attack(
        "bullet sourced from an unconfirmed fact",
        _mut(
            lambda cv, _l, facts: setattr(
                _first_bullet(cv),
                "sources",
                [
                    fact_ref(
                        next(
                            f.id
                            for f in facts
                            if f.origin is MACHINE and f.kind is FactKind.ACHIEVEMENT
                        )
                    )
                ],
            )
        ),
        IssueCode.SOURCE_UNCONFIRMED,
        "cv",
        always_error=True,
    ),
    Attack(
        "bullet sourced from someone else's fact",
        _mut(lambda cv, _l, _f: setattr(_first_bullet(cv), "sources", [fact_ref(uuid4())])),
        IssueCode.SOURCE_UNKNOWN,
        "cv",
        always_error=True,
    ),
    Attack(
        "skill renamed under a real fact id",
        _mut(lambda cv, _l, _f: setattr(cv.skills[0].skills[0], "name", "Kubernetes")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "skill pointing at an experience",
        _mut(
            lambda cv, _l, _f: cv.skills[0].skills.append(
                CvSkill(fact_id=cv.experiences[0].fact_id, name="Spark")
            )
        ),
        IssueCode.SOURCE_WRONG_KIND,
        "cv",
        always_error=True,
    ),
    Attack(
        "summary claims more years",
        _mut(
            lambda cv, _l, _f: setattr(
                cv,
                "summary",
                Line(
                    text="Eight years shipping data products; 30% of my time on mentoring.",
                    sources=[SourceRef(kind=EvidenceKind.PROFILE, ref="summary")],
                ),
            )
        ),
        IssueCode.UNSUPPORTED_NUMBER,  # "eight" against "five" in the profile
        "cv",
    ),
    Attack(
        "changed contact email",
        _mut(lambda cv, _l, _f: setattr(cv.identity, "email", "someone@else.com")),
        IssueCode.FIELD_CHANGED,
        "cv",
        always_error=True,
    ),
    Attack(
        "letter claims a missing skill",
        _letter_line("I also run production workloads on Kubernetes and Spark."),
        IssueCode.UNSUPPORTED_SKILL,
        "letter",
    ),
    Attack(
        "letter claims a doctorate",
        _letter_line(
            "I hold a PhD in Computer Science.",
            sources=None,
        ),
        IssueCode.UNSUPPORTED_TERM,
        "letter",
    ),
    Attack(
        "letter claims an award",
        _letter_line("My pipelines won an award in 2023."),
        IssueCode.UNSUPPORTED_NUMBER,
        "letter",
    ),
    Attack(
        "letter sentence with no source",
        _letter_line("I am a natural leader.", sources=[]),
        IssueCode.NO_SOURCE,
        "letter",
    ),
    Attack(
        "French: invented team size",
        _letter_line("J'ai dirigé une équipe de 12 personnes."),
        IssueCode.UNSUPPORTED_NUMBER,
        "letter",
    ),
    Attack(
        "courtesy formula turned into a claim",
        _mut(
            lambda _c, letter, _f: setattr(
                letter.paragraphs[-1][0], "text", "As a senior expert, I would welcome the chance."
            )
        ),
        IssueCode.COURTESY_CHANGED,
        "letter",
    ),
    Attack(
        "letter addressed to another company",
        _mut(lambda _c, letter, _f: setattr(letter, "company", "Initech")),
        IssueCode.FIELD_CHANGED,
        "letter",
        always_error=True,
    ),
]


def _check(
    cv: CvContent,
    letter: LetterContent,
    facts: list[Fact],
    profile: ProfileFields,
    job: Posting,
    doc: str,
) -> ValidationReport:
    return (
        validate_cv(cv, facts, profile)
        if doc == "cv"
        else validate_letter(letter, facts, profile, job)
    )


def _all_lines(cv: CvContent, letter: LetterContent) -> list[Line]:
    return [line for _, line in lines_of(cv) + lines_of(letter)]


@pytest.mark.parametrize("attack", ATTACKS, ids=lambda a: a.name)
def test_attacks_written_by_a_machine_are_errors(attack: Attack) -> None:
    cv, letter, facts, profile, job = _base()
    assert _check(cv, letter, facts, profile, job, attack.doc).errors == 0
    cv, letter = attack.mutate(cv, letter, facts)
    report = _check(cv, letter, facts, profile, job, attack.doc)
    codes = {i.code for i in report.issues if i.severity == "error"}
    assert attack.expected in codes, report.to_json()


@pytest.mark.parametrize(
    "attack", [a for a in ATTACKS if a.doc in ("cv", "letter")], ids=lambda a: a.name
)
def test_the_same_change_by_the_user_is_a_warning_unless_it_alters_facts(attack: Attack) -> None:
    cv, letter, facts, profile, job = _base()
    cv, letter = attack.mutate(cv, letter, facts)
    for line in _all_lines(cv, letter):
        line.origin = LineOrigin.EDITED
    report = _check(cv, letter, facts, profile, job, attack.doc)
    matching = [i for i in report.issues if i.code is attack.expected]
    if attack.expected is IssueCode.COURTESY_CHANGED:
        # Edited by the user, a formula is checked like any sentence: "senior expert" is flagged.
        assert any(
            i.code is IssueCode.UNSUPPORTED_TERM and i.severity == "warning" for i in report.issues
        )
        return
    assert matching, report.to_json()
    severities = {i.severity for i in matching}
    assert severities == ({"error"} if attack.always_error else {"warning"}), report.to_json()


def test_numbers_written_differently_are_still_supported() -> None:
    cv, _letter, facts, profile, _job = _base()
    ach = _by(FactKind.ACHIEVEMENT, facts)
    ach_with_thousands = replace(
        ach, fields=ach.fields.model_copy(update={"text": "Served 1,500 users at 99.9% uptime"})
    )
    facts = [ach_with_thousands if f.id == ach.id else f for f in facts]
    _first_bullet(cv).text = "Served 1 500 users at 99.9% uptime"
    _first_bullet(cv).sources = [fact_ref(ach.id)]
    assert validate_cv(cv, facts, profile).errors == 0
