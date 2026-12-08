"""The golden set (Phase 3 exit criterion): every pair lands in the range a recruiter expects."""

import pytest

from careerpilot.matching.domain.candidate import build_candidate
from careerpilot.matching.domain.requirements import read_requirements
from careerpilot.matching.domain.scoring import MatchResult, PostingView, compute_match
from tests.matching_golden import CASES, JOBS, PERSONAS, TODAY, Case


def run(case: Case) -> MatchResult:
    persona = PERSONAS[case.persona]
    job = JOBS[case.job]
    req = read_requirements(
        title=job.title,
        description=job.description,
        location=job.location,
        employment_type=job.employment_type,
    )
    view = PostingView(
        job.title, job.company, job.description, job.location, job.remote, job.employment_type
    )
    return compute_match(
        view, req, build_candidate(persona.facts, TODAY), persona.profile, persona.prefs
    )


def test_the_golden_set_has_twenty_pairs() -> None:
    assert len(CASES) == 20
    assert len({(c.persona, c.job) for c in CASES}) == 20


@pytest.mark.parametrize("case", CASES, ids=[f"{c.persona}-{c.job}" for c in CASES])
def test_golden_pair(case: Case) -> None:
    result = run(case)
    if case.low is None:
        assert result.score is None, result.explanation
    else:
        assert result.score is not None, result.explanation
        assert case.low <= result.score <= (case.high or 100), (
            f"{result.score} not in [{case.low}, {case.high}]: {case.why}\n{result.explanation}"
        )
    statuses = {s.requirement: s.status.value for s in result.skills}
    for requirement, expected in case.skills.items():
        assert statuses.get(requirement) == expected, (requirement, statuses)
    codes = {f.code.value for f in result.eligibility}
    for flag in case.flags:
        assert flag in codes, (flag, result.eligibility)
    if case.max_confidence is not None:
        assert result.confidence <= case.max_confidence
