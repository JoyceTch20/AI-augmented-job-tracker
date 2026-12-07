"""Knowledge domain rules: field schemas, provenance transitions, the agent write rule."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from careerpilot.knowledge.domain.facts import (
    USER_ORIGIN,
    AchievementFields,
    Fact,
    FactKind,
    Origin,
    Provenance,
    edited_by_user,
    ensure_actor,
    ensure_agent_may_modify,
    parse_fields,
    validated_by_user,
)
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields
from careerpilot.knowledge.domain.suggestions import (
    Suggestion,
    SuggestionStatus,
    accepted_origin,
)
from careerpilot.shared.errors import ConflictError, PermissionDeniedError, ValidationFailedError

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
EXTRACTED = Origin(
    Provenance.DOCUMENT_EXTRACTED,
    source_document_id=uuid4(),
    source_span={"quote": "Backend engineer at Acme"},
    confidence=0.9,
)


def fact(origin: Origin, kind: FactKind = FactKind.SKILL) -> Fact:
    fields = parse_fields(kind, {"name": "Python"})
    return Fact(uuid4(), uuid4(), kind, fields, origin, NOW, NOW)


class TestFieldSchemas:
    def test_valid_experience_is_normalised(self) -> None:
        f = parse_fields(
            FactKind.EXPERIENCE,
            {"company": "  Acme  ", "title": "Engineer", "start_ym": "2021-03", "end_ym": None},
        )
        assert f.model_dump()["company"] == "Acme"

    @pytest.mark.parametrize(
        ("kind", "data"),
        [
            (FactKind.EXPERIENCE, {"company": "Acme"}),  # title missing
            (FactKind.EXPERIENCE, {"company": "", "title": "x"}),  # blank
            (FactKind.EXPERIENCE, {"company": "A", "title": "B", "start_ym": "2021-13"}),
            (
                FactKind.EXPERIENCE,
                {"company": "A", "title": "B", "start_ym": "2022-01", "end_ym": "2021-12"},
            ),
            (FactKind.EXPERIENCE, {"company": "A", "title": "B", "salary": 1}),  # unknown field
            (FactKind.SKILL, {"name": "Go", "proficiency": 6}),
            (FactKind.LANGUAGE, {"language": "FR"}),  # ISO 639-1 is lowercase
            (FactKind.LANGUAGE, {"language": "fr", "level": "fluent"}),
            (FactKind.PROJECT, {"name": "x", "url": "javascript:alert(1)"}),
            (
                FactKind.CERTIFICATION,
                {"name": "x", "issued_ym": "2024-01", "expires_ym": "2023-01"},
            ),
            (FactKind.ACHIEVEMENT, {"text": "Did things"}),  # experience_id missing
        ],
    )
    def test_invalid_data_is_refused_with_a_reason(
        self, kind: FactKind, data: dict[str, object]
    ) -> None:
        with pytest.raises(ValidationFailedError) as err:
            parse_fields(kind, data)
        assert err.value.code == "FACT_INVALID" and kind.value in err.value.detail
        assert err.value.errors and all(
            {"loc", "msg", "type"} <= e.keys() for e in err.value.errors
        )

    def test_field_errors_name_the_field(self) -> None:
        with pytest.raises(ValidationFailedError) as err:
            parse_fields(FactKind.SKILL, {"name": "Go", "proficiency": 6, "years": -1})
        assert sorted(e["loc"][0] for e in err.value.errors) == ["proficiency", "years"]

    def test_achievement_points_at_its_experience(self) -> None:
        experience_id = uuid4()
        f = parse_fields(FactKind.ACHIEVEMENT, {"experience_id": str(experience_id), "text": "x"})
        assert isinstance(f, AchievementFields) and f.parent_id() == experience_id
        assert parse_fields(FactKind.SKILL, {"name": "x"}).parent_id() is None

    def test_profile_and_preferences_validate(self) -> None:
        ProfileFields(linkedin_url="https://www.linkedin.com/in/grace-hopper", country="FR")
        with pytest.raises(ValidationError):
            ProfileFields(linkedin_url="https://evil.example/in/x")
        with pytest.raises(ValidationError):
            ProfileFields(country="France")
        prefs = PreferenceFields(
            contract_types=["cdi"], locations=[{"label": "Paris", "radius_km": 30}]
        )
        assert prefs.salary_currency == "EUR"
        with pytest.raises(ValidationError):
            PreferenceFields(remote_policy="sometimes")


class TestProvenance:
    def test_user_edit_of_machine_fact_makes_it_validated_and_keeps_its_source(self) -> None:
        origin = edited_by_user(EXTRACTED, NOW)
        assert origin.provenance is Provenance.USER_VALIDATED and origin.validated_at == NOW
        assert origin.source_document_id == EXTRACTED.source_document_id

    def test_user_edit_of_own_fact_stays_user_provided(self) -> None:
        assert edited_by_user(USER_ORIGIN, NOW) == USER_ORIGIN

    def test_validation_is_idempotent(self) -> None:
        validated = validated_by_user(EXTRACTED, NOW)
        assert validated.provenance is Provenance.USER_VALIDATED
        assert validated_by_user(validated, datetime(2030, 1, 1, tzinfo=UTC)) == validated
        assert validated_by_user(USER_ORIGIN, NOW) == USER_ORIGIN

    @pytest.mark.parametrize("provenance", [Provenance.USER_PROVIDED, Provenance.USER_VALIDATED])
    def test_agents_cannot_modify_the_users_facts(self, provenance: Provenance) -> None:
        origin = Origin(
            provenance, validated_at=NOW if provenance is Provenance.USER_VALIDATED else None
        )
        with pytest.raises(PermissionDeniedError) as err:
            ensure_agent_may_modify(fact(origin))
        assert err.value.code == "FACT_PROTECTED"

    @pytest.mark.parametrize("provenance", [Provenance.DOCUMENT_EXTRACTED, Provenance.AI_INFERRED])
    def test_agents_may_refresh_machine_facts(self, provenance: Provenance) -> None:
        ensure_agent_may_modify(fact(Origin(provenance)))

    def test_origin_invariants(self) -> None:
        with pytest.raises(ValidationFailedError):
            Origin(Provenance.AI_INFERRED, confidence=1.5)
        with pytest.raises(ValidationFailedError):
            Origin(Provenance.DOCUMENT_EXTRACTED, validated_at=NOW)

    def test_actor_format(self) -> None:
        assert ensure_actor("agent:cv_extractor") == "agent:cv_extractor"
        for bad in ("agent:", "Agent:x", "admin", "agent:x;drop"):
            with pytest.raises(ValueError):
                ensure_actor(bad)


class TestSuggestions:
    def suggestion(self) -> Suggestion:
        return Suggestion(
            id=uuid4(),
            user_id=uuid4(),
            kind=FactKind.SKILL,
            target_id=None,
            proposed={"name": "Python"},
            reason="seen in CV",
            origin=EXTRACTED,
            created_by="agent:cv_extractor",
            status=SuggestionStatus.PENDING,
            created_at=NOW,
        )

    def test_decided_once(self) -> None:
        decided = self.suggestion().decide(SuggestionStatus.REJECTED, NOW)
        assert decided.status is SuggestionStatus.REJECTED and decided.decided_at == NOW
        with pytest.raises(ConflictError):
            decided.decide(SuggestionStatus.ACCEPTED, NOW)

    def test_accepted_fact_keeps_its_source_and_is_validated(self) -> None:
        origin = accepted_origin(self.suggestion(), NOW)
        assert origin.provenance is Provenance.USER_VALIDATED and origin.validated_at == NOW
        assert origin.source_span == {"quote": "Backend engineer at Acme"}
        assert origin.confidence == 0.9

    def test_suggestions_are_machine_made(self) -> None:
        with pytest.raises(ValidationFailedError):
            Suggestion(
                id=uuid4(),
                user_id=uuid4(),
                kind=FactKind.SKILL,
                target_id=None,
                proposed={},
                reason="",
                origin=USER_ORIGIN,
                created_by="agent:x",
                status=SuggestionStatus.PENDING,
                created_at=NOW,
            )
