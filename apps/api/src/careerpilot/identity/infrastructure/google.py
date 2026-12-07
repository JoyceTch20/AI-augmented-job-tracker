"""Sign in with Google: OpenID Connect authorization code flow with PKCE.

The ID token comes straight from Google's token endpoint over TLS, and is still fully verified
(signature against Google's published keys, issuer, audience, expiry, nonce) so that a
misconfigured proxy or a bug elsewhere cannot turn into an account takeover.
"""

import hmac
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
import structlog

from careerpilot.identity.domain.model import ExternalIdentity
from careerpilot.shared.errors import AuthenticationError

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 (an endpoint, not a secret)
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")

log = structlog.get_logger(__name__)


def _failed(reason: str) -> AuthenticationError:
    log.warning("oidc.google.rejected", reason=reason)
    return AuthenticationError("Google sign-in failed. Please try again.", code="OIDC_FAILED")


class GoogleOidcProvider:
    name = "google"

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        http: httpx.AsyncClient,
        jwks_ttl_seconds: float = 3600,
        leeway_seconds: float = 60,
    ) -> None:
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._http = http
        self._jwks_ttl = jwks_ttl_seconds
        self._leeway = leeway_seconds
        self._keys: dict[str, jwt.PyJWK] = {}
        self._keys_fetched_at = 0.0

    def authorization_url(
        self, *, state: str, nonce: str, code_challenge: str, reauth: bool
    ) -> str:
        params = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            # The user always picks the account explicitly; for re-auth we also ask Google for a
            # fresh login (max_age=0) and check auth_time when Google returns it.
            "prompt": "select_account",
        }
        if reauth:
            params["max_age"] = "0"
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    async def exchange(self, *, code: str, code_verifier: str, nonce: str) -> ExternalIdentity:
        try:
            response = await self._http.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "code_verifier": code_verifier,
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "redirect_uri": self._redirect_uri,
                },
                headers={"accept": "application/json"},
                timeout=10,
            )
        except httpx.HTTPError as exc:
            raise _failed("token_endpoint_unreachable") from exc
        if response.status_code != 200:
            raise _failed(f"token_endpoint_status_{response.status_code}")
        id_token = response.json().get("id_token")
        if not isinstance(id_token, str):
            raise _failed("no_id_token")
        claims = await self._verify(id_token, nonce)
        return ExternalIdentity(
            provider=self.name,
            subject=str(claims["sub"]),
            email=str(claims.get("email") or ""),
            email_verified=claims.get("email_verified") in (True, "true"),
            display_name=str(claims.get("name") or ""),
            auth_time=(
                datetime.fromtimestamp(int(claims["auth_time"]), UTC)
                if "auth_time" in claims
                else None
            ),
        )

    async def _verify(self, id_token: str, nonce: str) -> dict[str, Any]:
        try:
            kid = jwt.get_unverified_header(id_token).get("kid")
        except jwt.PyJWTError as exc:
            raise _failed("malformed_token") from exc
        key = await self._key(kid)
        try:
            claims: dict[str, Any] = jwt.decode(
                id_token,
                key=key,
                algorithms=["RS256"],
                audience=self._client_id,
                issuer=ISSUERS,
                leeway=self._leeway,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise _failed(f"invalid_token:{type(exc).__name__}") from exc
        aud = claims["aud"]
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != self._client_id:
            raise _failed("azp_mismatch")
        if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise _failed("nonce_mismatch")
        if not claims.get("email"):
            raise _failed("no_email")
        return claims

    async def _key(self, kid: object) -> jwt.PyJWK:
        if not isinstance(kid, str):
            raise _failed("no_kid")
        stale = time.monotonic() - self._keys_fetched_at > self._jwks_ttl
        if stale or kid not in self._keys:
            await self._refresh_keys(force=not stale)
        key = self._keys.get(kid)
        if key is None:
            raise _failed("unknown_kid")
        return key

    async def _refresh_keys(self, *, force: bool) -> None:
        # Unknown kid with fresh keys: Google may have rotated; refetch at most once a minute.
        if force and time.monotonic() - self._keys_fetched_at < 60:
            return
        try:
            response = await self._http.get(JWKS_URL, timeout=10)
            response.raise_for_status()
            jwks = jwt.PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, jwt.PyJWTError, ValueError) as exc:
            raise _failed("jwks_unavailable") from exc
        self._keys = {k.key_id: k for k in jwks.keys if k.key_id}
        self._keys_fetched_at = time.monotonic()
