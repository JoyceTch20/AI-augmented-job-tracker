"""Matching: one job's compatibility breakdown, refreshing scores, the weighting preset.

The word is "compatibility" everywhere (FR-03.4): a score says how a profile and a posting
line up, never the chance of being hired.
"""

from datetime import datetime
from typing import Annotated, Any, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from pydantic import BaseModel

from careerpilot.matching.application.ports import MatchRecord
from careerpilot.matching.application.services import MatchingService
from careerpilot.matching.domain.scoring import (
    CONFIG_VERSION,
    ENGINE_VERSION,
    LABELS,
    PRESET_LABELS,
    PRESETS,
    Dimension,
    confidence_label,
)
from careerpilot.shared.api.auth import Principal, current_principal

router = APIRouter(tags=["matching"])
CurrentUser = Annotated[Principal, Depends(current_principal)]


def _svc(request: Request) -> MatchingService:
    return cast(MatchingService, request.app.state.matching)


class MatchDimensionOut(BaseModel):
    dimension: Dimension
    label: str
    value: float | None  # 0..1; null: not counted (no data)
    weight: int
    rationale: str


class SkillMatchOut(BaseModel):
    requirement: str
    importance: Literal["required", "preferred"]
    status: Literal["matched", "transferable", "missing"]
    via: str | None  # for "transferable": your skill in the same family
    evidence_fact_ids: list[UUID]


class EligibilityFlagOut(BaseModel):
    code: Literal["work_permit", "language", "degree", "excluded_company"]
    severity: Literal["warning", "info"]
    message: str


class LanguageRequirementOut(BaseModel):
    language: str
    level: str
    mandatory: bool


class JobRequirementsOut(BaseModel):
    min_years: int | None
    degree_level: int | None  # years after the baccalaureate
    degree_mandatory: bool
    languages: list[LanguageRequirementOut]
    work_permit_required: bool
    contract: str | None
    seniority: str | None
    country: str | None


class MatchOut(BaseModel):
    job_id: UUID
    score: int | None  # compatibility 0-100; null: not enough to compare
    confidence: float
    confidence_label: Literal["high", "medium", "low"]
    preset: str
    explanation: str
    dimensions: list[MatchDimensionOut]
    skills: list[SkillMatchOut]
    strengths: list[str]
    weaknesses: list[str]
    eligibility: list[EligibilityFlagOut]
    not_counted: list[str]
    requirements: JobRequirementsOut
    computed_at: datetime


def match_out(record: MatchRecord) -> MatchOut:
    r: dict[str, Any] = record.result
    return MatchOut(
        job_id=record.posting_id,
        score=record.score,
        confidence=record.confidence,
        confidence_label=cast(Any, confidence_label(record.confidence)),
        preset=record.preset,
        explanation=r["explanation"],
        dimensions=[
            MatchDimensionOut(
                dimension=Dimension(name),
                label=LABELS[Dimension(name)],
                value=d["value"],
                weight=d["weight"],
                rationale=d["rationale"],
            )
            for name, d in r["sub_scores"].items()
        ],
        skills=[
            SkillMatchOut(
                requirement=s["requirement"],
                importance=s["importance"],
                status=s["status"],
                via=s.get("via"),
                evidence_fact_ids=s["evidence_fact_ids"],
            )
            for s in r["skills"]
        ],
        strengths=r["strengths"],
        weaknesses=r["weaknesses"],
        eligibility=[EligibilityFlagOut(**f) for f in r["eligibility"]],
        not_counted=r.get("unknown", []),
        requirements=JobRequirementsOut(**r["requirements"]),
        computed_at=record.updated_at,
    )


class MatchingPresetOut(BaseModel):
    name: str
    label: str
    weights: dict[Dimension, int]


class MatchingConfigOut(BaseModel):
    preset: str
    presets: list[MatchingPresetOut]
    engine_version: int
    config_version: int


class MatchingConfigIn(BaseModel):
    preset: Literal["balanced", "skills_first", "preferences_first"]


class MatchingRefreshOut(BaseModel):
    stale: int  # open jobs whose score is missing or out of date
    total: int
    queued: bool  # a background refresh was queued by this call


def _config(preset: str) -> MatchingConfigOut:
    return MatchingConfigOut(
        preset=preset,
        presets=[
            MatchingPresetOut(name=name, label=PRESET_LABELS[name], weights=dict(weights))
            for name, weights in PRESETS.items()
        ],
        engine_version=ENGINE_VERSION,
        config_version=CONFIG_VERSION,
    )


@router.get("/jobs/{job_id}/match")
async def get_match(request: Request, user: CurrentUser, job_id: UUID) -> MatchOut:
    """The job's compatibility breakdown, recomputed first if the profile or job changed."""
    return match_out(await _svc(request).match(user.user_id, job_id))


@router.post("/matching/refresh", status_code=status.HTTP_202_ACCEPTED)
async def refresh(request: Request, user: CurrentUser) -> MatchingRefreshOut:
    """Queue a refresh of out-of-date scores (no-op when everything is current)."""
    result = await _svc(request).request_refresh(user.user_id)
    return MatchingRefreshOut(stale=result.stale, total=result.total, queued=result.queued)


@router.get("/matching/config")
async def get_config(request: Request, user: CurrentUser) -> MatchingConfigOut:
    return _config(await _svc(request).get_preset(user.user_id))


@router.put("/matching/config")
async def put_config(
    request: Request, user: CurrentUser, body: MatchingConfigIn
) -> MatchingConfigOut:
    return _config(await _svc(request).set_preset(user.user_id, body.preset))
