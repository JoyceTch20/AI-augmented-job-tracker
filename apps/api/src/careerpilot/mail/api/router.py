"""Connect, inspect and disconnect Gmail. Tokens never appear in any response."""

import base64
import json
from datetime import datetime
from typing import Annotated, cast
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from careerpilot.mail.application.services import ConnectFlow, MailService
from careerpilot.settings import Settings
from careerpilot.shared.api.auth import Principal, current_principal
from careerpilot.shared.errors import AuthenticationError, DomainError

router = APIRouter(tags=["mail"])
CurrentUser = Annotated[Principal, Depends(current_principal)]

FLOW_COOKIE_MAX_AGE = 600
RETURN_PATH = "/settings/integrations"


def _svc(request: Request) -> MailService:
    return cast(MailService, request.app.state.mail)


def _cookie_name(settings: Settings) -> str:
    return "__Host-cp_gmail" if settings.cookie_secure else "cp_gmail"


def _encode(flow: ConnectFlow) -> str:
    raw = json.dumps(
        {"u": str(flow.user_id), "s": flow.state, "v": flow.code_verifier}, separators=(",", ":")
    )
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode(value: str | None) -> ConnectFlow | None:
    if not value or len(value) > 1024:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        return ConnectFlow(UUID(str(data["u"])), str(data["s"]), str(data["v"]))
    except (ValueError, KeyError, TypeError):
        return None


def _back(**params: str) -> RedirectResponse:
    return RedirectResponse(
        f"{RETURN_PATH}?{urlencode(params)}", status_code=status.HTTP_303_SEE_OTHER
    )


class GmailOut(BaseModel):
    enabled: bool  # configured on this server
    connected: bool
    status: str | None
    account_email: str | None
    connected_at: datetime | None
    last_used_at: datetime | None
    last_error: str | None


@router.get("/integrations/gmail")
async def gmail_status(request: Request, user: CurrentUser) -> GmailOut:
    svc = _svc(request)
    view = await svc.status(user.user_id)
    return GmailOut(
        enabled=svc.enabled,
        connected=view is not None and view.status.value == "connected",
        status=view.status.value if view else None,
        account_email=view.account_email if view else None,
        connected_at=view.connected_at if view else None,
        last_used_at=view.last_used_at if view else None,
        last_error=view.last_error if view else None,
    )


@router.get(
    "/integrations/gmail/connect",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
)
async def gmail_connect(request: Request, user: CurrentUser) -> RedirectResponse:
    """Send the browser to Google's consent screen. A navigation, not an API call."""
    settings = cast(Settings, request.app.state.settings)
    try:
        url, flow = _svc(request).begin_connect(user.user_id)
    except DomainError as exc:
        return _back(gmail_error=exc.code)
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        _cookie_name(settings),
        _encode(flow),
        max_age=FLOW_COOKIE_MAX_AGE,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",  # sent on Google's top-level redirect back to us
        path="/",
    )
    return response


@router.get(
    "/integrations/gmail/callback",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
)
async def gmail_callback(
    request: Request,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=512)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> RedirectResponse:
    settings = cast(Settings, request.app.state.settings)
    name = _cookie_name(settings)
    flow = _decode(request.cookies.get(name))

    def done(response: RedirectResponse) -> RedirectResponse:
        response.delete_cookie(name, path="/", secure=settings.cookie_secure)
        return response

    try:
        principal = await current_principal(request)
    except AuthenticationError:
        return done(RedirectResponse("/login", status_code=status.HTTP_303_SEE_OTHER))
    if flow is None:
        return done(_back(gmail_error="OAUTH_STATE_MISMATCH"))
    if error is not None or not code or not state:
        return done(_back(gmail_error="OAUTH_DENIED"))
    try:
        await _svc(request).complete_connect(principal.user_id, flow, state=state, code=code)
    except DomainError as exc:
        return done(_back(gmail_error=exc.code))
    return done(_back(gmail="connected"))


@router.delete("/integrations/gmail", status_code=status.HTTP_204_NO_CONTENT)
async def gmail_disconnect(request: Request, user: CurrentUser) -> None:
    await _svc(request).disconnect(user.user_id)
