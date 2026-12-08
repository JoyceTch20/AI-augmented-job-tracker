"""Application drafts: build a CV and letter for a job, edit, check, preview and approve.

Approval needs the exact versions the user looked at (their content hashes), rendered, with no
errors; warnings must be acknowledged. Nothing here sends anything anywhere.
"""

from datetime import datetime, timedelta
from typing import Annotated, Literal, cast
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field

from careerpilot.builder.application.services import BuilderService
from careerpilot.builder.domain.content import TEMPLATE_LABELS, CvContent, LetterContent, Template
from careerpilot.builder.domain.drafts import (
    DocKind,
    Draft,
    DraftStatus,
    DraftVersion,
    RenderStatus,
)
from careerpilot.builder.domain.selection import Posting
from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.shared.errors import TooManyRequestsError
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter, limit_key

router = APIRouter(tags=["applications"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

BUILD_LIMIT = 20  # per user per hour: each build compiles two PDFs
EDIT_LIMIT = 120
WINDOW = timedelta(hours=1)


def _svc(request: Request) -> BuilderService:
    return cast(BuilderService, request.app.state.builder)


def _limit(scope: str, limit: int):  # type: ignore[no-untyped-def]
    async def check(request: Request, user: CurrentUser) -> None:
        db = cast(Database, request.app.state.db)
        async with db.transaction() as tx:
            count = await SqlRateLimitCounter(tx.session).hit(
                limit_key("user", scope, str(user.user_id)), WINDOW
            )
        if count > limit:
            raise TooManyRequestsError(
                "Too many requests in the last hour. Try again later.",
                code="RATE_LIMITED",
                retry_after=int(WINDOW.total_seconds()),
            )

    return check


# --- schemas ---------------------------------------------------------------------------------


class CvTemplateOut(BaseModel):
    name: Template
    label: str


class DraftIssueOut(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    path: str  # where in the document, e.g. "experiences[0].bullets[1]"; "" for the whole
    message: str


class DraftVersionSummaryOut(BaseModel):
    id: UUID
    kind: DocKind
    number: int
    edited: bool
    content_sha256: str
    errors: int
    warnings: int
    render_status: RenderStatus
    created_at: datetime


class _VersionBase(DraftVersionSummaryOut):
    issues: list[DraftIssueOut]
    render_error: str | None
    pdf_pages: int | None
    rendered_at: datetime | None


class CvVersionOut(_VersionBase):
    content: CvContent


class LetterVersionOut(_VersionBase):
    content: LetterContent


class DraftOut(BaseModel):
    id: UUID
    job_id: UUID
    job_title: str
    company: str
    language: Literal["en", "fr"]
    template: Template
    max_pages: int
    status: DraftStatus
    error: str | None
    run_id: UUID | None
    approved_cv_version_id: UUID | None
    approved_letter_version_id: UUID | None
    approved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class DraftDetailOut(DraftOut):
    cv: CvVersionOut | None
    letter: LetterVersionOut | None


class DraftStartIn(BaseModel):
    language: Literal["en", "fr"] = "en"
    template: Template = Template.CLASSIC
    max_pages: Literal[1, 2] = 1
    replace: bool = False  # discard the job's current draft and build a new one


class CvEditIn(BaseModel):
    content: CvContent


class LetterEditIn(BaseModel):
    content: LetterContent


class DraftApproveIn(BaseModel):
    cv_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    letter_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    acknowledge_warnings: bool = False


# --- mapping ---------------------------------------------------------------------------------


def _issues(v: DraftVersion) -> list[DraftIssueOut]:
    raw = list(v.validation.get("issues", [])) + list(v.pdf_checks)
    return [DraftIssueOut.model_validate(i) for i in raw]


def _summary(v: DraftVersion) -> DraftVersionSummaryOut:
    return DraftVersionSummaryOut(
        id=v.id,
        kind=v.kind,
        number=v.number,
        edited=v.edited,
        content_sha256=v.content_sha256,
        errors=v.errors,
        warnings=v.warnings,
        render_status=v.render_status,
        created_at=v.created_at,
    )


def _version(v: DraftVersion) -> CvVersionOut | LetterVersionOut:
    base = _summary(v).model_dump() | {
        "issues": _issues(v),
        "render_error": v.render_error,
        "pdf_pages": v.pdf_pages,
        "rendered_at": v.rendered_at,
        "content": v.content,
    }
    return (
        CvVersionOut.model_validate(base)
        if v.kind is DocKind.CV
        else LetterVersionOut.model_validate(base)
    )


def _draft(d: Draft, posting: Posting) -> dict[str, object]:
    return {
        "id": d.id,
        "job_id": d.posting_id,
        "job_title": posting.title,
        "company": posting.company,
        "language": d.language,
        "template": d.template,
        "max_pages": d.max_pages,
        "status": d.status,
        "error": d.error,
        "run_id": d.run_id,
        "approved_cv_version_id": d.approved_cv_version_id,
        "approved_letter_version_id": d.approved_letter_version_id,
        "approved_at": d.approved_at,
        "created_at": d.created_at,
        "updated_at": d.updated_at,
    }


async def _detail(svc: BuilderService, user_id: UUID, draft_id: UUID) -> DraftDetailOut:
    draft, cv, letter = await svc.get(user_id, draft_id)
    posting = await svc.postings.posting(user_id, draft.posting_id)
    return DraftDetailOut.model_validate(
        _draft(draft, posting)
        | {"cv": _version(cv) if cv else None, "letter": _version(letter) if letter else None}
    )


# --- routes ----------------------------------------------------------------------------------


@router.get("/cv-templates")
async def list_templates(user: CurrentUser) -> list[CvTemplateOut]:
    return [CvTemplateOut(name=t, label=TEMPLATE_LABELS[t]) for t in Template]


@router.post(
    "/jobs/{job_id}/application-draft",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_limit("draft_build", BUILD_LIMIT))],
)
async def start_draft(
    request: Request, user: CurrentUser, job_id: UUID, body: DraftStartIn
) -> DraftDetailOut:
    """Build a CV and letter for this job from your confirmed facts (in the background).
    409 DRAFT_EXISTS when the job already has one, unless `replace` is set."""
    svc = _svc(request)
    draft = await svc.start(
        user.user_id,
        job_id,
        language=body.language,
        template=body.template,
        max_pages=body.max_pages,
        replace=body.replace,
    )
    return await _detail(svc, user.user_id, draft.id)


@router.get("/application-drafts")
async def list_drafts(
    request: Request, user: CurrentUser, job_id: UUID | None = None
) -> list[DraftOut]:
    """Your drafts, most recently changed first (discarded ones are left out)."""
    svc = _svc(request)
    if job_id is not None:
        found = await svc.for_posting(user.user_id, job_id)
        drafts = [found] if found else []
    else:
        drafts = await svc.list_drafts(user.user_id)
    out = []
    for d in drafts:
        posting = await svc.postings.posting(user.user_id, d.posting_id)
        out.append(DraftOut.model_validate(_draft(d, posting)))
    return out


@router.get("/application-drafts/{draft_id}")
async def get_draft(request: Request, user: CurrentUser, draft_id: UUID) -> DraftDetailOut:
    """The draft with its latest CV and letter, their checks and their render status."""
    return await _detail(_svc(request), user.user_id, draft_id)


@router.get("/application-drafts/{draft_id}/versions")
async def list_versions(
    request: Request, user: CurrentUser, draft_id: UUID, kind: DocKind = Query()
) -> list[DraftVersionSummaryOut]:
    return [_summary(v) for v in await _svc(request).versions(user.user_id, draft_id, kind)]


@router.get("/application-drafts/{draft_id}/versions/{version_id}")
async def get_version(
    request: Request, user: CurrentUser, draft_id: UUID, version_id: UUID
) -> CvVersionOut | LetterVersionOut:
    return _version(await _svc(request).version(user.user_id, draft_id, version_id))


@router.get(
    "/application-drafts/{draft_id}/versions/{version_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def get_pdf(
    request: Request,
    user: CurrentUser,
    draft_id: UUID,
    version_id: UUID,
    download: bool = False,
) -> Response:
    """The compiled PDF. Shown inline for the preview (we generated it from our own templates);
    `download=true` saves it instead."""
    svc = _svc(request)
    version, data = await svc.pdf(user.user_id, draft_id, version_id)
    draft, _, _ = await svc.get(user.user_id, draft_id)
    posting = await svc.postings.posting(user.user_id, draft.posting_id)
    label = "CV" if version.kind is DocKind.CV else "Letter"
    name = f"{label} - {posting.company} - v{version.number}.pdf"
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_").replace('"', "")
    mode = "attachment" if download else "inline"
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (
                f"{mode}; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"
            ),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.put(
    "/application-drafts/{draft_id}/cv",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_limit("draft_edit", EDIT_LIMIT))],
)
async def edit_cv(
    request: Request, user: CurrentUser, draft_id: UUID, body: CvEditIn
) -> CvVersionOut:
    """Save your changes as a new version (checked now, compiled in the background)."""
    version = await _svc(request).edit(
        user.user_id, draft_id, DocKind.CV, body.content.model_dump(mode="json")
    )
    return cast(CvVersionOut, _version(version))


@router.put(
    "/application-drafts/{draft_id}/letter",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_limit("draft_edit", EDIT_LIMIT))],
)
async def edit_letter(
    request: Request, user: CurrentUser, draft_id: UUID, body: LetterEditIn
) -> LetterVersionOut:
    version = await _svc(request).edit(
        user.user_id, draft_id, DocKind.LETTER, body.content.model_dump(mode="json")
    )
    return cast(LetterVersionOut, _version(version))


@router.post("/application-drafts/{draft_id}/approve")
async def approve(
    request: Request, user: CurrentUser, draft_id: UUID, body: DraftApproveIn
) -> DraftDetailOut:
    """Approve the CV and letter you are looking at. 409 VERSION_CHANGED when either changed
    since, HAS_ERRORS, NOT_RENDERED, or WARNINGS_NOT_ACKNOWLEDGED."""
    svc = _svc(request)
    await svc.approve(
        user.user_id,
        draft_id,
        cv_sha256=body.cv_sha256,
        letter_sha256=body.letter_sha256,
        acknowledge_warnings=body.acknowledge_warnings,
    )
    return await _detail(svc, user.user_id, draft_id)


@router.post("/application-drafts/{draft_id}/reopen")
async def reopen(request: Request, user: CurrentUser, draft_id: UUID) -> DraftDetailOut:
    svc = _svc(request)
    await svc.reopen(user.user_id, draft_id)
    return await _detail(svc, user.user_id, draft_id)


@router.post("/application-drafts/{draft_id}/discard")
async def discard(request: Request, user: CurrentUser, draft_id: UUID) -> DraftDetailOut:
    svc = _svc(request)
    await svc.discard(user.user_id, draft_id)
    return await _detail(svc, user.user_id, draft_id)


@router.post(
    "/application-drafts/{draft_id}/retry",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_limit("draft_build", BUILD_LIMIT))],
)
async def retry(request: Request, user: CurrentUser, draft_id: UUID) -> DraftDetailOut:
    svc = _svc(request)
    await svc.retry(user.user_id, draft_id)
    return await _detail(svc, user.user_id, draft_id)
