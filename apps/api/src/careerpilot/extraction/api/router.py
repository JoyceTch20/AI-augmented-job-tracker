"""AI features: status and consent, CV fact extraction runs."""

from datetime import datetime
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from pydantic import BaseModel, Field

from careerpilot.extraction.application.services import AiStatus, ExtractionService
from careerpilot.extraction.domain.model import ExtractionRun, ExtractionStatus
from careerpilot.shared.api.auth import Principal, current_principal

router = APIRouter(tags=["ai"])
CurrentUser = Annotated[Principal, Depends(current_principal)]


def _svc(request: Request) -> ExtractionService:
    return cast(ExtractionService, request.app.state.extraction)


class AiStatusOut(BaseModel):
    configured: bool  # False: the server has no AI provider key
    model: str | None
    notice_version: str
    consent: bool  # the user agreed to the current notice
    consent_granted_at: datetime | None
    spent_usd: float  # this calendar month (UTC)
    budget_usd: float


class ConsentIn(BaseModel):
    notice_version: Annotated[str, Field(max_length=20)]


class ExtractionRunOut(BaseModel):
    id: UUID
    document_id: UUID
    version_id: UUID
    status: ExtractionStatus
    proposed_count: int
    dropped_count: int  # items discarded: quote not in the CV, or invalid
    error: str | None
    created_at: datetime
    finished_at: datetime | None


def _status_out(s: AiStatus) -> AiStatusOut:
    return AiStatusOut(
        configured=s.configured,
        model=s.model,
        notice_version=s.notice_version,
        consent=s.consent_granted_at is not None,
        consent_granted_at=s.consent_granted_at,
        spent_usd=round(s.spent_microusd / 1_000_000, 4),
        budget_usd=round(s.budget_microusd / 1_000_000, 2),
    )


def run_out(r: ExtractionRun) -> ExtractionRunOut:
    return ExtractionRunOut(
        id=r.id,
        document_id=r.document_id,
        version_id=r.version_id,
        status=r.status,
        proposed_count=r.proposed_count,
        dropped_count=r.dropped_count,
        error=r.error,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


@router.get("/ai/status")
async def ai_status(request: Request, user: CurrentUser) -> AiStatusOut:
    return _status_out(await _svc(request).status(user.user_id))


@router.put("/ai/consent")
async def grant_consent(request: Request, user: CurrentUser, body: ConsentIn) -> AiStatusOut:
    return _status_out(await _svc(request).grant_consent(user.user_id, body.notice_version))


@router.delete("/ai/consent")
async def withdraw_consent(request: Request, user: CurrentUser) -> AiStatusOut:
    return _status_out(await _svc(request).withdraw_consent(user.user_id))


@router.post("/documents/{document_id}/extract", status_code=status.HTTP_202_ACCEPTED)
async def start_extraction(
    request: Request, user: CurrentUser, document_id: UUID
) -> ExtractionRunOut:
    return run_out(await _svc(request).start(user.user_id, document_id))


@router.get("/extraction-runs")
async def list_runs(
    request: Request,
    user: CurrentUser,
    document_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[ExtractionRunOut]:
    return [run_out(r) for r in await _svc(request).list_runs(user.user_id, document_id, limit)]
