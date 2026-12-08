"""Profile, preferences, professional facts and suggestions.

Fact routes are generated per kind (`/facts/experiences`, `/facts/skills`, ...) so that each
request and response body has its exact schema in the OpenAPI contract.
"""

from datetime import datetime
from typing import Annotated, Any, Literal, Union, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field, create_model

from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.knowledge.domain.facts import FIELDS, Fact, FactFields, FactKind, Provenance
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields
from careerpilot.knowledge.domain.revisions import Entity, Revision
from careerpilot.knowledge.domain.suggestions import Suggestion, SuggestionStatus
from careerpilot.shared.api.auth import Principal, current_principal

router = APIRouter(tags=["knowledge"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

SLUGS: dict[FactKind, str] = {
    FactKind.EXPERIENCE: "experiences",
    FactKind.ACHIEVEMENT: "achievements",
    FactKind.EDUCATION: "education",
    FactKind.PROJECT: "projects",
    FactKind.SKILL: "skills",
    FactKind.CERTIFICATION: "certifications",
    FactKind.LANGUAGE: "languages",
}


def _svc(request: Request) -> KnowledgeService:
    return cast(KnowledgeService, request.app.state.knowledge)


class OriginOut(BaseModel):
    provenance: Provenance
    source_document_id: UUID | None
    source_span: dict[str, Any] | None
    confidence: float | None
    validated_at: datetime | None


class FactOutBase(BaseModel):
    id: UUID
    origin: OriginOut
    created_at: datetime
    updated_at: datetime


# Models built at import time from the field schemas; typed as Any where mypy cannot follow.
_Literal, _Union = cast(Any, Literal), cast(Any, Union)


def _out_model(kind: FactKind) -> type[FactOutBase]:
    name = "".join(part.capitalize() for part in kind.value.split("_")) + "Out"
    fields: dict[str, Any] = {"kind": (_Literal[kind.value], ...), "data": (FIELDS[kind], ...)}
    model: type[FactOutBase] = create_model(name, __base__=FactOutBase, **fields)
    return model


OUT: dict[FactKind, type[FactOutBase]] = {kind: _out_model(kind) for kind in FactKind}
AnyFactOut: Any = Annotated[_Union[tuple(OUT.values())], Field(discriminator="kind")]
_knowledge_fields: dict[str, Any] = {SLUGS[k]: (list[OUT[k]], ...) for k in FactKind}  # type: ignore[valid-type]
KnowledgeOut: type[BaseModel] = create_model("KnowledgeOut", **_knowledge_fields)


def fact_out(fact: Fact) -> FactOutBase:
    o = fact.origin
    return OUT[fact.kind].model_validate(
        {
            "id": fact.id,
            "kind": fact.kind.value,
            "data": fact.fields,
            "origin": OriginOut(
                provenance=o.provenance,
                source_document_id=o.source_document_id,
                source_span=o.source_span,
                confidence=o.confidence,
                validated_at=o.validated_at,
            ),
            "created_at": fact.created_at,
            "updated_at": fact.updated_at,
        }
    )


class RevisionOut(BaseModel):
    id: int
    op: str
    actor: str
    reason: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    created_at: datetime


def revision_out(r: Revision) -> RevisionOut:
    if r.id is None or r.created_at is None:
        raise ValueError("revision has not been stored")
    return RevisionOut(
        id=r.id,
        op=r.op.value,
        actor=r.actor,
        reason=r.reason,
        before=r.before,
        after=r.after,
        created_at=r.created_at,
    )


class SuggestionOut(BaseModel):
    id: UUID
    kind: FactKind
    target_id: UUID | None
    proposed: dict[str, Any]
    reason: str
    provenance: Provenance
    source_document_id: UUID | None
    source_span: dict[str, Any] | None
    confidence: float | None
    created_by: str
    status: SuggestionStatus
    created_at: datetime
    decided_at: datetime | None
    fact_id: UUID | None
    parent_suggestion_id: UUID | None


def suggestion_out(s: Suggestion) -> SuggestionOut:
    return SuggestionOut(
        id=s.id,
        kind=s.kind,
        target_id=s.target_id,
        proposed=s.proposed,
        reason=s.reason,
        provenance=s.origin.provenance,
        source_document_id=s.origin.source_document_id,
        source_span=s.origin.source_span,
        confidence=s.origin.confidence,
        created_by=s.created_by,
        status=s.status,
        created_at=s.created_at,
        decided_at=s.decided_at,
        fact_id=s.fact_id,
        parent_suggestion_id=s.parent_suggestion_id,
    )


class AcceptIn(BaseModel):
    # The user's edited version of the proposal, validated against the kind's schema.
    data: dict[str, Any] | None = None


# --- profile & preferences -------------------------------------------------------------------


@router.get("/profile")
async def get_profile(request: Request, user: CurrentUser) -> ProfileFields:
    return await _svc(request).get_profile(user.user_id)


@router.put("/profile")
async def put_profile(body: ProfileFields, request: Request, user: CurrentUser) -> ProfileFields:
    return await _svc(request).put_profile(user.user_id, body)


@router.get("/profile/history")
async def profile_history(request: Request, user: CurrentUser) -> list[RevisionOut]:
    revisions = await _svc(request).history(user.user_id, Entity.PROFILE, user.user_id)
    return [revision_out(r) for r in revisions]


@router.get("/preferences")
async def get_preferences(request: Request, user: CurrentUser) -> PreferenceFields:
    return await _svc(request).get_preferences(user.user_id)


@router.put("/preferences")
async def put_preferences(
    body: PreferenceFields, request: Request, user: CurrentUser
) -> PreferenceFields:
    return await _svc(request).put_preferences(user.user_id, body)


@router.get("/preferences/history")
async def preferences_history(request: Request, user: CurrentUser) -> list[RevisionOut]:
    revisions = await _svc(request).history(user.user_id, Entity.PREFERENCES, user.user_id)
    return [revision_out(r) for r in revisions]


# --- facts -------------------------------------------------------------------------------------


@router.get("/facts", response_model=KnowledgeOut)
async def all_facts(request: Request, user: CurrentUser) -> dict[str, list[FactOutBase]]:
    """Everything in the user's knowledge base, grouped by kind."""
    grouped: dict[str, list[FactOutBase]] = {slug: [] for slug in SLUGS.values()}
    for fact in await _svc(request).list_facts(user.user_id):
        grouped[SLUGS[fact.kind]].append(fact_out(fact))
    return grouped


@router.get("/facts/{fact_id}/history")
async def fact_history(fact_id: UUID, request: Request, user: CurrentUser) -> list[RevisionOut]:
    revisions = await _svc(request).history(user.user_id, Entity.FACT, fact_id)
    return [revision_out(r) for r in revisions]


def _register_kind(kind: FactKind) -> None:
    slug, fields_model, out_model = SLUGS[kind], FIELDS[kind], OUT[kind]
    singular = kind.value

    async def list_kind(request: Request, user: CurrentUser) -> list[FactOutBase]:
        return [fact_out(f) for f in await _svc(request).list_facts(user.user_id, kind)]

    async def create_kind(
        body: fields_model,  # type: ignore[valid-type]
        request: Request,
        user: CurrentUser,
    ) -> FactOutBase:
        data = cast(FactFields, body).model_dump(mode="json")
        return fact_out(await _svc(request).create_fact(user.user_id, kind, data))

    async def update_kind(
        fact_id: UUID,
        body: fields_model,  # type: ignore[valid-type]
        request: Request,
        user: CurrentUser,
    ) -> FactOutBase:
        data = cast(FactFields, body).model_dump(mode="json")
        return fact_out(await _svc(request).update_fact(user.user_id, kind, fact_id, data))

    async def validate_kind(fact_id: UUID, request: Request, user: CurrentUser) -> FactOutBase:
        return fact_out(await _svc(request).validate_fact(user.user_id, kind, fact_id))

    async def delete_kind(fact_id: UUID, request: Request, user: CurrentUser) -> None:
        await _svc(request).delete_fact(user.user_id, kind, fact_id)

    base = f"/facts/{slug}"
    router.add_api_route(
        base,
        list_kind,
        methods=["GET"],
        response_model=list[out_model],  # type: ignore[valid-type]
        operation_id=f"list_{slug}",
        name=f"list_{slug}",
    )
    router.add_api_route(
        base,
        create_kind,
        methods=["POST"],
        response_model=out_model,
        status_code=status.HTTP_201_CREATED,
        operation_id=f"create_{singular}",
    )
    router.add_api_route(
        f"{base}/{{fact_id}}",
        update_kind,
        methods=["PUT"],
        response_model=out_model,
        operation_id=f"update_{singular}",
    )
    router.add_api_route(
        f"{base}/{{fact_id}}/validate",
        validate_kind,
        methods=["POST"],
        response_model=out_model,
        operation_id=f"validate_{singular}",
    )
    router.add_api_route(
        f"{base}/{{fact_id}}",
        delete_kind,
        methods=["DELETE"],
        status_code=status.HTTP_204_NO_CONTENT,
        operation_id=f"delete_{singular}",
    )


for _kind in FactKind:
    _register_kind(_kind)


# --- suggestions -------------------------------------------------------------------------------


@router.get("/suggestions")
async def list_suggestions(
    request: Request,
    user: CurrentUser,
    status_: Annotated[SuggestionStatus | None, Query(alias="status")] = SuggestionStatus.PENDING,
) -> list[SuggestionOut]:
    return [suggestion_out(s) for s in await _svc(request).list_suggestions(user.user_id, status_)]


@router.post("/suggestions/{suggestion_id}/accept", response_model=AnyFactOut)
async def accept_suggestion(
    suggestion_id: UUID, body: AcceptIn, request: Request, user: CurrentUser
) -> FactOutBase:
    fact = await _svc(request).accept_suggestion(user.user_id, suggestion_id, body.data)
    return fact_out(fact)


@router.post("/suggestions/{suggestion_id}/reject")
async def reject_suggestion(
    suggestion_id: UUID, request: Request, user: CurrentUser
) -> SuggestionOut:
    return suggestion_out(await _svc(request).reject_suggestion(user.user_id, suggestion_id))
