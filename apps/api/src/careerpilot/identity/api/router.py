import base64
import json
from datetime import datetime, timedelta
from typing import Annotated, Literal, cast
from urllib.parse import urlencode
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr, Field, SecretStr

from careerpilot.identity.application.services import AuthService, IssuedSession
from careerpilot.identity.domain.model import OAuthFlow, SignInIntent, safe_next_path
from careerpilot.settings import Settings
from careerpilot.shared.api.auth import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    Principal,
    current_principal,
    require_recent_auth,
)
from careerpilot.shared.api.rate_limit import ip_rate_limit
from careerpilot.shared.errors import AuthenticationError, DomainError

router = APIRouter(tags=["auth"])


class RegisterIn(BaseModel):
    email: EmailStr
    password: SecretStr = Field(min_length=12, max_length=1024)
    display_name: str = Field(default="", max_length=200)
    locale: Literal["fr", "en"] = "fr"


class LoginIn(BaseModel):
    email: str = Field(max_length=320)
    password: SecretStr = Field(max_length=1024)


class MeOut(BaseModel):
    id: UUID
    email: str
    display_name: str
    locale: str
    role: str


def _auth(request: Request) -> AuthService:
    return cast(AuthService, request.app.state.auth_service)


def _set_session_cookies(request: Request, response: Response, issued: IssuedSession) -> None:
    settings = cast(Settings, request.app.state.settings)
    max_age = int((issued.session.absolute_expires_at - issued.session.created_at).total_seconds())
    common = {"secure": settings.cookie_secure, "samesite": "lax", "path": "/", "max_age": max_age}
    response.set_cookie(SESSION_COOKIE, issued.token, httponly=True, **common)  # type: ignore[arg-type]
    # Readable by the web app, which echoes it in X-CSRF-Token on unsafe requests.
    response.set_cookie(CSRF_COOKIE, issued.csrf_token, httponly=False, **common)  # type: ignore[arg-type]


def _me(issued: IssuedSession) -> MeOut:
    u = issued.user
    return MeOut(id=u.id, email=u.email, display_name=u.display_name, locale=u.locale, role=u.role)


@router.post(
    "/auth/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(ip_rate_limit("register"))],
)
async def register(body: RegisterIn, request: Request, response: Response) -> MeOut:
    issued = await _auth(request).register(
        body.email,
        body.password.get_secret_value(),
        body.display_name,
        body.locale,
        user_agent=request.headers.get("user-agent"),
    )
    _set_session_cookies(request, response, issued)
    return _me(issued)


@router.post("/auth/login", dependencies=[Depends(ip_rate_limit("login"))])
async def login(body: LoginIn, request: Request, response: Response) -> MeOut:
    issued = await _auth(request).login(
        body.email, body.password.get_secret_value(), user_agent=request.headers.get("user-agent")
    )
    _set_session_cookies(request, response, issued)
    return _me(issued)


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    principal: Annotated[Principal, Depends(current_principal)],
) -> None:
    await _auth(request).logout(principal.user_id, principal.session_id)
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


class MeDetailOut(MeOut):
    sign_in_methods: list[str]  # "password" and/or provider names, e.g. ["google"]


@router.get("/me")
async def me(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> MeDetailOut:
    return MeDetailOut(
        id=principal.user_id,
        email=principal.email,
        display_name=principal.display_name,
        locale=principal.locale,
        role=principal.role,
        sign_in_methods=await _auth(request).sign_in_methods(principal.user_id),
    )


class ReauthIn(BaseModel):
    password: SecretStr = Field(max_length=1024)


class SessionOut(BaseModel):
    id: UUID
    created_at: datetime
    last_seen_at: datetime
    user_agent: str | None
    current: bool


@router.post(
    "/auth/reauth",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(ip_rate_limit("login"))],
)
async def reauthenticate(
    body: ReauthIn, request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> None:
    await _auth(request).reauthenticate(
        principal.user_id, principal.session_id, body.password.get_secret_value()
    )


@router.get("/me/sessions")
async def list_sessions(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> list[SessionOut]:
    sessions = await _auth(request).list_sessions(principal.user_id)
    return [
        SessionOut(
            id=s.id,
            created_at=s.created_at,
            last_seen_at=s.last_seen_at,
            user_agent=s.user_agent,
            current=s.id == principal.session_id,
        )
        for s in sessions
    ]


@router.delete("/me/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: UUID, request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> None:
    await _auth(request).revoke_session(principal.user_id, session_id)


class RevokedOut(BaseModel):
    revoked: int


@router.post("/me/sessions/revoke-others")
async def revoke_other_sessions(
    request: Request, principal: Annotated[Principal, Depends(current_principal)]
) -> RevokedOut:
    settings = cast(Settings, request.app.state.settings)
    require_recent_auth(principal, timedelta(minutes=settings.reauth_window_minutes))
    count = await _auth(request).revoke_other_sessions(principal.user_id, principal.session_id)
    return RevokedOut(revoked=count)


# --- Sign in with an OpenID Connect provider (Google) ------------------------------------

FLOW_COOKIE_MAX_AGE = 600  # seconds the user has to finish at the provider


class ProvidersOut(BaseModel):
    providers: list[str]


def _flow_cookie_name(settings: Settings) -> str:
    # __Host- cookies must be Secure, host-only and path=/: no subdomain can plant one.
    return "__Host-cp_oauth" if settings.cookie_secure else "cp_oauth"


def _encode_flow(flow: OAuthFlow) -> str:
    raw = json.dumps(
        {
            "p": flow.provider,
            "s": flow.state,
            "n": flow.nonce,
            "v": flow.code_verifier,
            "i": flow.intent.value,
            "x": flow.next_path,
        },
        separators=(",", ":"),
    )
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _decode_flow(value: str | None) -> OAuthFlow | None:
    if not value or len(value) > 2048:
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        return OAuthFlow(
            provider=str(data["p"]),
            state=str(data["s"]),
            nonce=str(data["n"]),
            code_verifier=str(data["v"]),
            intent=SignInIntent(data["i"]),
            next_path=safe_next_path(str(data["x"])),
        )
    except (ValueError, KeyError, TypeError):
        return None


def _redirect(path: str, **params: str) -> RedirectResponse:
    target = f"{path}?{urlencode(params)}" if params else path
    return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)


@router.get("/auth/providers")
async def providers(request: Request) -> ProvidersOut:
    return ProvidersOut(providers=_auth(request).enabled_providers())


@router.get(
    "/auth/{provider}/start",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
    dependencies=[Depends(ip_rate_limit("login"))],
)
async def start_external(
    provider: str,
    request: Request,
    intent: SignInIntent = SignInIntent.LOGIN,
    next_path: Annotated[str | None, Query(alias="next", max_length=200)] = None,
) -> RedirectResponse:
    """Redirect to the provider. A browser navigation, not an API call."""
    settings = cast(Settings, request.app.state.settings)
    url, flow = _auth(request).begin_external(provider, intent, next_path)
    response = RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        _flow_cookie_name(settings),
        _encode_flow(flow),
        max_age=FLOW_COOKIE_MAX_AGE,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",  # sent on the provider's top-level redirect back to us
        path="/",
    )
    return response


@router.get(
    "/auth/{provider}/callback",
    status_code=status.HTTP_303_SEE_OTHER,
    response_class=RedirectResponse,
    dependencies=[Depends(ip_rate_limit("login"))],
)
async def external_callback(
    provider: str,
    request: Request,
    code: Annotated[str | None, Query(max_length=2048)] = None,
    state: Annotated[str | None, Query(max_length=512)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> RedirectResponse:
    """The provider sends the browser back here. Errors become redirects with a code."""
    settings = cast(Settings, request.app.state.settings)
    cookie_name = _flow_cookie_name(settings)
    flow = _decode_flow(request.cookies.get(cookie_name))
    reauth = flow is not None and flow.intent is SignInIntent.REAUTH

    def fail(code_: str) -> RedirectResponse:
        if reauth and flow is not None:
            response = _redirect(flow.next_path, reauth_error=code_)
        else:
            response = _redirect("/login", error=code_)
        response.delete_cookie(cookie_name, path="/", secure=settings.cookie_secure)
        return response

    if flow is None or flow.provider != provider:
        return fail("OAUTH_STATE_MISMATCH")
    if error is not None or not code or not state:
        return fail("OAUTH_DENIED")
    try:
        if reauth:
            try:
                principal = await current_principal(request)
            except AuthenticationError:
                return _redirect("/login", error="SESSION_INVALID")
            await _auth(request).complete_external_reauth(
                flow,
                state=state,
                code=code,
                user_id=principal.user_id,
                session_id=principal.session_id,
            )
            response = _redirect(flow.next_path, reauth="ok")
        else:
            issued = await _auth(request).complete_external_sign_in(
                flow, state=state, code=code, user_agent=request.headers.get("user-agent")
            )
            response = _redirect(flow.next_path)
            _set_session_cookies(request, response, issued)
    except DomainError as exc:
        return fail(exc.code)
    response.delete_cookie(cookie_name, path="/", secure=settings.cookie_secure)
    return response
