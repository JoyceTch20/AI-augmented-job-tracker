"""Outreach messages. Nothing here sends: a send request becomes an approval in your Inbox."""

from datetime import datetime, timedelta
from typing import Annotated, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints

from careerpilot.outreach.application.services import Fields, MessageView, OutreachService
from careerpilot.outreach.domain.messages import (
    Channel,
    Language,
    Message,
    MessageStatus,
    RecipientSource,
)
from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.shared.errors import TooManyRequestsError
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter, limit_key

router = APIRouter(tags=["outreach"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

WINDOW = timedelta(hours=1)
WRITE_LIMIT = 120
GMAIL_LIMIT = 30


def _svc(request: Request) -> OutreachService:
    return cast(OutreachService, request.app.state.outreach)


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


Short = Annotated[str, StringConstraints(max_length=320)]


class CreateIn(BaseModel):
    channel: Channel
    language: Language = Language.EN
    recipient_email: Short | None = None
    recipient_name: Annotated[str, StringConstraints(max_length=200)] | None = None
    linkedin_url: Annotated[str, StringConstraints(max_length=300)] | None = None


class EditIn(BaseModel):
    subject: Annotated[str, StringConstraints(max_length=300)] | None = None
    body: Annotated[str, StringConstraints(max_length=20_000)] | None = None
    recipient_email: Short | None = None
    recipient_name: Annotated[str, StringConstraints(max_length=200)] | None = None
    linkedin_url: Annotated[str, StringConstraints(max_length=300)] | None = None
    attach_documents: bool | None = None


class SentIn(BaseModel):
    sent_at: datetime | None = None


class IssueOut(BaseModel):
    code: str
    severity: str
    field: str
    message: str


class MessageOut(BaseModel):
    id: UUID
    application_id: UUID
    channel: Channel
    language: Language
    status: MessageStatus
    subject: str | None
    body: str
    recipient_email: str | None
    recipient_name: str | None
    recipient_source: RecipientSource | None
    recipient_verified: bool = Field(
        default=False, description="Always false: CareerPilot verifies no address."
    )
    linkedin_url: str | None
    attach_documents: bool
    approval_id: UUID | None
    sent_at: datetime | None
    copied_at: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime


class MessageDetailOut(MessageOut):
    issues: list[IssueOut]
    attachments: list[str]
    mailto: str | None
    approval_status: str | None
    char_count: int


class RecipientOut(BaseModel):
    email: str
    source: RecipientSource


def _out(m: Message) -> MessageOut:
    return MessageOut(
        id=m.id,
        application_id=m.application_id,
        channel=m.channel,
        language=m.language,
        status=m.status,
        subject=m.subject,
        body=m.body,
        recipient_email=m.recipient_email,
        recipient_name=m.recipient_name,
        recipient_source=m.recipient_source,
        linkedin_url=m.linkedin_url,
        attach_documents=m.attach_documents,
        approval_id=m.approval_id,
        sent_at=m.sent_at,
        copied_at=m.copied_at,
        last_error=m.last_error,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def _detail(v: MessageView) -> MessageDetailOut:
    return MessageDetailOut(
        **_out(v.message).model_dump(),
        issues=[
            IssueOut(code=i.code, severity=i.severity.value, field=i.field, message=i.message)
            for i in v.issues
        ],
        attachments=v.attachments,
        mailto=v.mailto,
        approval_status=v.approval_status,
        char_count=len(v.message.body),
    )


@router.get("/applications/{app_id}/outreach")
async def list_messages(app_id: UUID, request: Request, user: CurrentUser) -> list[MessageOut]:
    return [_out(m) for m in await _svc(request).list_messages(user.user_id, app_id)]


@router.get("/outreach")
async def list_all_messages(
    request: Request, user: CurrentUser, limit: Annotated[int, Query(ge=1, le=200)] = 100
) -> list[MessageOut]:
    return [_out(m) for m in await _svc(request).list_messages(user.user_id, None, limit)]


@router.get("/applications/{app_id}/outreach/recipients")
async def recipients(app_id: UUID, request: Request, user: CurrentUser) -> list[RecipientOut]:
    """Addresses found in the job posting. Never guessed, never verified."""
    return [
        RecipientOut(email=s.email, source=s.source)
        for s in await _svc(request).suggestions(user.user_id, app_id)
    ]


@router.post(
    "/applications/{app_id}/outreach",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(_limit("outreach_write", WRITE_LIMIT))],
)
async def create_message(
    app_id: UUID, body: CreateIn, request: Request, user: CurrentUser
) -> MessageDetailOut:
    svc = _svc(request)
    m = await svc.create(
        user.user_id,
        app_id,
        channel=body.channel,
        language=body.language,
        recipient_email=body.recipient_email,
        recipient_name=body.recipient_name,
        linkedin_url=body.linkedin_url,
    )
    return _detail(await svc.view(user.user_id, m.id))


@router.get("/outreach/{message_id}")
async def get_message(message_id: UUID, request: Request, user: CurrentUser) -> MessageDetailOut:
    return _detail(await _svc(request).view(user.user_id, message_id))


@router.patch(
    "/outreach/{message_id}", dependencies=[Depends(_limit("outreach_write", WRITE_LIMIT))]
)
async def edit_message(
    message_id: UUID, body: EditIn, request: Request, user: CurrentUser
) -> MessageDetailOut:
    svc = _svc(request)
    await svc.edit(user.user_id, message_id, Fields(**body.model_dump()))
    return _detail(await svc.view(user.user_id, message_id))


@router.delete("/outreach/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(message_id: UUID, request: Request, user: CurrentUser) -> None:
    await _svc(request).delete(user.user_id, message_id)


@router.post("/outreach/{message_id}/copied")
async def mark_copied(message_id: UUID, request: Request, user: CurrentUser) -> MessageDetailOut:
    svc = _svc(request)
    await svc.mark_copied(user.user_id, message_id)
    return _detail(await svc.view(user.user_id, message_id))


@router.post("/outreach/{message_id}/sent-manually")
async def mark_sent_manually(
    message_id: UUID, request: Request, user: CurrentUser, body: SentIn | None = None
) -> MessageDetailOut:
    """You sent it yourself (LinkedIn, your mail app). Nothing is sent from here."""
    svc = _svc(request)
    await svc.mark_sent_manually(user.user_id, message_id, body.sent_at if body else None)
    return _detail(await svc.view(user.user_id, message_id))


@router.get(
    "/outreach/{message_id}/eml",
    response_class=Response,
    responses={200: {"content": {"message/rfc822": {}}, "description": "The email as a file"}},
)
async def download_eml(message_id: UUID, request: Request, user: CurrentUser) -> Response:
    filename, raw = await _svc(request).eml(user.user_id, message_id)
    return Response(
        content=raw,
        media_type="message/rfc822",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/outreach/{message_id}/gmail-draft",
    dependencies=[Depends(_limit("outreach_gmail", GMAIL_LIMIT))],
)
async def create_gmail_draft(
    message_id: UUID, request: Request, user: CurrentUser
) -> MessageDetailOut:
    """Put a copy in your Gmail drafts (or ask first, if you chose that in Permissions)."""
    return _detail(await _svc(request).create_gmail_draft(user.user_id, message_id))


@router.post(
    "/outreach/{message_id}/send-request",
    dependencies=[Depends(_limit("outreach_gmail", GMAIL_LIMIT))],
)
async def request_send(message_id: UUID, request: Request, user: CurrentUser) -> MessageDetailOut:
    """Ask to send. Creates an approval of this exact email; nothing is sent until you approve."""
    return _detail(await _svc(request).request_send(user.user_id, message_id))


@router.post("/outreach/{message_id}/cancel")
async def cancel_request(message_id: UUID, request: Request, user: CurrentUser) -> MessageDetailOut:
    svc = _svc(request)
    await svc.cancel(user.user_id, message_id)
    return _detail(await svc.view(user.user_id, message_id))
