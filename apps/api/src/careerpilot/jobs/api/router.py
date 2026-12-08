"""Jobs: the feed, imports by link or pasted text, followed ATS boards, discovery runs."""

from datetime import datetime, timedelta
from typing import Annotated, Any, cast
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, StringConstraints

from careerpilot.jobs.application.records import (
    DiscoveryRunRecord,
    PostingQuery,
    PostingSort,
    RunState,
)
from careerpilot.jobs.application.services import Imported, JobsService
from careerpilot.jobs.domain.postings import (
    Board,
    Decision,
    Posting,
    PostingStatus,
    RemoteMode,
    Sighting,
    SourceKind,
)
from careerpilot.jobs.infrastructure.sources import SOURCES
from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.shared.errors import TooManyRequestsError
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter, limit_key

router = APIRouter(tags=["jobs"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

IMPORT_LIMIT = 30  # per user per hour: each import fetches a page on the user's behalf
IMPORT_WINDOW = timedelta(hours=1)


def _svc(request: Request) -> JobsService:
    return cast(JobsService, request.app.state.jobs)


async def import_rate_limit(request: Request, user: CurrentUser) -> None:
    db = cast(Database, request.app.state.db)
    async with db.transaction() as tx:
        count = await SqlRateLimitCounter(tx.session).hit(
            limit_key("user", "job_import", str(user.user_id)), IMPORT_WINDOW
        )
    if count > IMPORT_LIMIT:
        raise TooManyRequestsError(
            "Too many imports in the last hour. Try again later.",
            code="RATE_LIMITED",
            retry_after=int(IMPORT_WINDOW.total_seconds()),
        )


def safe_link(url: str | None) -> str | None:
    """Only http(s) links reach the browser (a source could send `javascript:`)."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    return url.strip() if parts.scheme in ("http", "https") and parts.hostname else None


# --- schemas ---------------------------------------------------------------------------------


class SightingOut(BaseModel):
    source: SourceKind
    source_url: str | None
    source_ref: str | None
    collected_at: datetime


class JobSummaryOut(BaseModel):
    id: UUID
    title: str
    company: str
    location: str | None
    remote: RemoteMode
    employment_type: str | None
    apply_url: str | None
    posted_at: datetime | None
    status: PostingStatus
    decision: Decision
    starred: bool
    discovered_via: SourceKind
    first_seen_at: datetime
    last_seen_at: datetime
    sources: list[SightingOut]
    # Compatibility (0-100) and its confidence (0-1), from matching; null until computed or
    # when there is not enough to compare. Never a chance of being hired.
    match_score: int | None = None
    match_confidence: float | None = None


class JobOut(JobSummaryOut):
    description: str  # plain text; never HTML


class ImportedOut(BaseModel):
    job: JobOut
    created: bool  # False: you already had this job (the source was added to it)


class ImportUrlIn(BaseModel):
    url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2000)]


Line = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ImportTextIn(BaseModel):
    title: Line
    company: Line
    text: Annotated[str, StringConstraints(min_length=1, max_length=50_000)]
    location: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


class JobPatchIn(BaseModel):
    decision: Decision | None = None
    starred: bool | None = None


class BoardIn(BaseModel):
    kind: SourceKind
    token: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class BoardPatchIn(BaseModel):
    enabled: bool


class BoardOut(BaseModel):
    id: UUID
    kind: SourceKind
    token: str
    name: str
    enabled: bool
    created_at: datetime
    last_run_at: datetime | None
    last_error: str | None
    last_count: int | None


class SourceOut(BaseModel):
    kind: SourceKind
    name: str
    docs: str
    tos_reviewed_at: str


class DiscoveryRunOut(BaseModel):
    id: UUID
    trigger: str
    status: RunState
    boards: int
    fetched: int
    new: int
    updated: int
    filtered_out: int
    closed: int
    errors: list[dict[str, Any]]
    created_at: datetime
    finished_at: datetime | None


def _sighting(s: Sighting) -> SightingOut:
    return SightingOut(
        source=s.source,
        source_url=safe_link(s.source_url),
        source_ref=s.source_ref,
        collected_at=s.collected_at,
    )


def _summary(p: Posting) -> dict[str, Any]:
    return {
        "id": p.id,
        "title": p.title,
        "company": p.company,
        "location": p.location,
        "remote": p.remote,
        "employment_type": p.employment_type,
        "apply_url": safe_link(p.apply_url),
        "posted_at": p.posted_at,
        "status": p.status,
        "decision": p.decision,
        "starred": p.starred,
        "discovered_via": p.discovered_via,
        "first_seen_at": p.first_seen_at,
        "last_seen_at": p.last_seen_at,
        "sources": [_sighting(s) for s in p.sources],
        "match_score": p.match_score,
        "match_confidence": p.match_confidence,
    }


def job_out(p: Posting) -> JobOut:
    return JobOut(**_summary(p), description=p.description)


def _imported(result: Imported, response: Response) -> ImportedOut:
    response.status_code = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
    return ImportedOut(job=job_out(result.posting), created=result.created)


def board_out(b: Board) -> BoardOut:
    return BoardOut(
        id=b.id,
        kind=b.kind,
        token=b.token,
        name=b.name,
        enabled=b.enabled,
        created_at=b.created_at,
        last_run_at=b.last_run_at,
        last_error=b.last_error,
        last_count=b.last_count,
    )


def run_out(r: DiscoveryRunRecord) -> DiscoveryRunOut:
    return DiscoveryRunOut(
        id=r.id,
        trigger=r.trigger.value,
        status=r.status,
        boards=r.boards,
        fetched=r.fetched,
        new=r.new,
        updated=r.updated,
        filtered_out=r.filtered_out,
        closed=r.closed,
        errors=r.errors,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


# --- the feed --------------------------------------------------------------------------------


@router.get("/jobs")
async def list_jobs(
    request: Request,
    user: CurrentUser,
    decision: Decision | None = None,
    starred: bool | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    source: SourceKind | None = None,
    remote: RemoteMode | None = None,
    include_closed: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
    sort: PostingSort = PostingSort.RECENT,
) -> list[JobSummaryOut]:
    query = PostingQuery(
        decision,
        starred,
        (q or "").strip() or None,
        source,
        remote,
        include_closed,
        limit,
        offset,
        sort,
    )
    postings = await _svc(request).list_postings(user.user_id, query)
    return [JobSummaryOut(**_summary(p)) for p in postings]


@router.get("/jobs/{job_id}")
async def get_job(request: Request, user: CurrentUser, job_id: UUID) -> JobOut:
    return job_out(await _svc(request).get_posting(user.user_id, job_id))


@router.patch("/jobs/{job_id}")
async def update_job(request: Request, user: CurrentUser, job_id: UUID, body: JobPatchIn) -> JobOut:
    posting = await _svc(request).decide(
        user.user_id, job_id, decision=body.decision, starred=body.starred
    )
    return job_out(await _svc(request).get_posting(user.user_id, posting.id))


@router.post(
    "/jobs/import-url",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(import_rate_limit)],
)
async def import_url(
    request: Request, response: Response, user: CurrentUser, body: ImportUrlIn
) -> ImportedOut:
    return _imported(await _svc(request).import_url(user.user_id, body.url), response)


@router.post(
    "/jobs/import-text",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(import_rate_limit)],
)
async def import_text(
    request: Request, response: Response, user: CurrentUser, body: ImportTextIn
) -> ImportedOut:
    result = await _svc(request).import_text(
        user.user_id,
        title=body.title,
        company=body.company,
        text=body.text,
        location=body.location,
        url=safe_link(body.url),
    )
    return _imported(result, response)


# --- sources and boards -----------------------------------------------------------------------


@router.get("/job-sources")
async def job_sources(user: CurrentUser) -> list[SourceOut]:
    return [
        SourceOut(kind=s.kind, name=s.name, docs=s.docs, tos_reviewed_at=s.tos_reviewed_at)
        for s in SOURCES.values()
    ]


@router.get("/job-boards")
async def list_boards(request: Request, user: CurrentUser) -> list[BoardOut]:
    return [board_out(b) for b in await _svc(request).list_boards(user.user_id)]


@router.post("/job-boards", status_code=status.HTTP_201_CREATED)
async def follow_board(request: Request, user: CurrentUser, body: BoardIn) -> BoardOut:
    return board_out(await _svc(request).follow_board(user.user_id, body.kind, body.token))


@router.patch("/job-boards/{board_id}")
async def update_board(
    request: Request, user: CurrentUser, board_id: UUID, body: BoardPatchIn
) -> BoardOut:
    return board_out(await _svc(request).set_board_enabled(user.user_id, board_id, body.enabled))


@router.delete("/job-boards/{board_id}", status_code=status.HTTP_204_NO_CONTENT)
async def unfollow_board(request: Request, user: CurrentUser, board_id: UUID) -> None:
    await _svc(request).unfollow_board(user.user_id, board_id)


# --- discovery ---------------------------------------------------------------------------------


@router.post("/discovery/runs", status_code=status.HTTP_202_ACCEPTED)
async def start_discovery(request: Request, user: CurrentUser) -> DiscoveryRunOut:
    return run_out(await _svc(request).start_discovery(user.user_id))


@router.get("/discovery/runs")
async def list_discovery_runs(
    request: Request, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=50)] = 10
) -> list[DiscoveryRunOut]:
    return [run_out(r) for r in await _svc(request).list_runs(user.user_id, limit)]
