"""Your data: export it, delete your account, see what is connected (ADR-0016)."""

from datetime import timedelta
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, StringConstraints

from careerpilot.account.application.services import AccountService
from careerpilot.settings import Settings
from careerpilot.shared.api.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Principal,
    current_principal,
    require_recent_auth,
)
from careerpilot.shared.errors import TooManyRequestsError
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.rate_limits import SqlRateLimitCounter, limit_key

router = APIRouter(tags=["account"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

EXPORT_LIMIT = 5
EXPORT_WINDOW = timedelta(days=1)


def _svc(request: Request) -> AccountService:
    return cast(AccountService, request.app.state.account)


async def _export_limit(request: Request, user: CurrentUser) -> None:
    db = cast(Database, request.app.state.db)
    async with db.transaction() as tx:
        count = await SqlRateLimitCounter(tx.session).hit(
            limit_key("user", "export", str(user.user_id)), EXPORT_WINDOW
        )
    if count > EXPORT_LIMIT:
        raise TooManyRequestsError(
            "You can export your data 5 times a day. Try again tomorrow.",
            code="RATE_LIMITED",
            retry_after=int(EXPORT_WINDOW.total_seconds()),
        )


class IntegrationOut(BaseModel):
    key: str
    name: str
    state: str  # connected | not_connected | configured | not_configured | planned
    detail: str


class DeletionIn(BaseModel):
    confirm_email: Annotated[str, StringConstraints(strip_whitespace=True, max_length=320)]


@router.get(
    "/me/export",
    response_class=Response,
    dependencies=[Depends(_export_limit)],
    responses={200: {"content": {"application/zip": {}}, "description": "A ZIP of your data"}},
)
async def export_my_data(request: Request, user: CurrentUser) -> Response:
    """Everything CareerPilot holds about you: data.json plus your files, as a ZIP."""
    export = await _svc(request).export(user.user_id)
    return Response(
        content=export.content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{export.filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/me/deletion", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(
    request: Request, response: Response, user: CurrentUser, body: DeletionIn
) -> None:
    """Delete your account and all your data now. Needs a recent identity confirmation and
    your email address typed back. This cannot be undone."""
    settings = cast(Settings, request.app.state.settings)
    require_recent_auth(user, timedelta(minutes=settings.reauth_window_minutes))
    await _svc(request).delete_account(user.user_id, body.confirm_email)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


@router.get("/settings/integrations")
async def list_integrations(request: Request, user: CurrentUser) -> list[IntegrationOut]:
    """What is connected or configured. No secret, key or path is ever shown."""
    return [
        IntegrationOut(key=i.key, name=i.name, state=i.state, detail=i.detail)
        for i in await _svc(request).integrations(user.user_id)
    ]
