"""Google OAuth for Gmail (authorization code + PKCE) and the two Gmail API calls.

Tokens and response bodies are never logged: only status codes and Google's error codes.
"""

import base64
from typing import Any
from urllib.parse import urlencode

import httpx
import structlog

from careerpilot.mail.application.ports import (
    AccessTokenRejectedError,
    Grant,
    MailProviderError,
    Refreshed,
    TokenRevokedError,
)
from careerpilot.mail.domain.connections import REQUESTED_SCOPES

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (an endpoint, not a secret)
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GMAIL_URL = "https://gmail.googleapis.com/gmail/v1/users/me"

log = structlog.get_logger(__name__)


def _google_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, str):
        return err[:60]
    if isinstance(err, dict):
        return str(err.get("status") or err.get("code") or "")[:60]
    return ""


def _failed(what: str, response: httpx.Response | None = None) -> MailProviderError:
    status = response.status_code if response is not None else None
    log.warning(
        "gmail.call_failed",
        call=what,
        status=status,
        error=_google_error(response) if response is not None else "unreachable",
    )
    return MailProviderError("Gmail did not accept the request. Try again later.")


class GoogleMailOAuth:
    def __init__(
        self, *, client_id: str, client_secret: str, redirect_uri: str, http: httpx.AsyncClient
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http = http

    def authorization_url(self, *, state: str, code_challenge: str, login_hint: str | None) -> str:
        params = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": " ".join(REQUESTED_SCOPES),
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",  # a refresh token, so drafts work after an hour
            "prompt": "consent",  # Google only returns a refresh token on consent
            "include_granted_scopes": "false",
        }
        if login_hint:
            params["login_hint"] = login_hint
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    async def _token(self, data: dict[str, str], what: str) -> dict[str, Any]:
        try:
            response = await self._http.post(
                TOKEN_URL,
                data={**data, "client_id": self._client_id, "client_secret": self._client_secret},
                headers={"accept": "application/json"},
                timeout=10,
            )
        except httpx.HTTPError as exc:
            raise _failed(what) from exc
        if response.status_code == 400 and _google_error(response) == "invalid_grant":
            if what == "refresh":
                raise TokenRevokedError
            raise MailProviderError(
                "Google refused the code. Try connecting again.", code="OAUTH_CODE_REFUSED"
            )
        if response.status_code != 200:
            raise _failed(what, response)
        body = response.json()
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
            raise _failed(what, response)
        return body

    async def exchange(self, *, code: str, code_verifier: str) -> Grant:
        body = await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "code_verifier": code_verifier,
                "redirect_uri": self._redirect_uri,
            },
            "exchange",
        )
        access = str(body["access_token"])
        return Grant(
            access_token=access,
            refresh_token=body.get("refresh_token")
            if isinstance(body.get("refresh_token"), str)
            else None,
            expires_in=int(body["expires_in"]) if body.get("expires_in") else None,
            scopes=str(body.get("scope") or "").split(),
            email=await self._email(access),
        )

    async def _email(self, access_token: str) -> str:
        try:
            response = await self._http.get(
                USERINFO_URL, headers={"authorization": f"Bearer {access_token}"}, timeout=10
            )
        except httpx.HTTPError as exc:
            raise _failed("userinfo") from exc
        if response.status_code != 200:
            raise _failed("userinfo", response)
        body = response.json()
        email = body.get("email") if isinstance(body, dict) else None
        if not isinstance(email, str) or "@" not in email or body.get("email_verified") is False:
            raise _failed("userinfo", response)
        return email[:320]

    async def refresh(self, refresh_token: str) -> Refreshed:
        body = await self._token(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}, "refresh"
        )
        return Refreshed(
            access_token=str(body["access_token"]),
            expires_in=int(body["expires_in"]) if body.get("expires_in") else None,
        )

    async def revoke(self, token: str) -> None:
        try:
            response = await self._http.post(
                REVOKE_URL,
                data={"token": token},
                headers={"content-type": "application/x-www-form-urlencoded"},
                timeout=10,
            )
        except httpx.HTTPError as exc:
            raise _failed("revoke") from exc
        # 400 invalid_token: already revoked or expired, which is what we want.
        if response.status_code not in (200, 400):
            raise _failed("revoke", response)


class GmailApi:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def _post(self, path: str, body: dict[str, Any], access_token: str, what: str) -> str:
        try:
            response = await self._http.post(
                f"{GMAIL_URL}{path}",
                json=body,
                headers={"authorization": f"Bearer {access_token}"},
                timeout=30,
            )
        except httpx.HTTPError as exc:
            raise _failed(what) from exc
        if response.status_code == 401:
            raise AccessTokenRejectedError
        if response.status_code not in (200, 201):
            raise _failed(what, response)
        result = response.json()
        ident = result.get("id") if isinstance(result, dict) else None
        if not isinstance(ident, str):
            raise _failed(what, response)
        return ident[:200]

    async def create_draft(self, access_token: str, raw: bytes) -> str:
        encoded = base64.urlsafe_b64encode(raw).decode("ascii")
        return await self._post("/drafts", {"message": {"raw": encoded}}, access_token, "draft")

    async def send(self, access_token: str, raw: bytes) -> str:
        encoded = base64.urlsafe_b64encode(raw).decode("ascii")
        return await self._post("/messages/send", {"raw": encoded}, access_token, "send")
