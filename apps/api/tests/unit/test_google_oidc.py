"""The real Google provider adapter, against a local fake of Google's endpoints.

Tokens are signed with a key generated here, so every verification path really runs.
"""

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from careerpilot.identity.application.services import pkce_challenge
from careerpilot.identity.infrastructure.google import (
    AUTHORIZE_URL,
    JWKS_URL,
    TOKEN_URL,
    GoogleOidcProvider,
)
from careerpilot.shared.errors import AuthenticationError

CLIENT_ID = "client-123.apps.googleusercontent.com"
NONCE = "nonce-abc"


def _private_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


SIGNING_KEY = _private_key()
OTHER_KEY = _private_key()


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**data, "kid": kid, "alg": "RS256", "use": "sig"}


@dataclass
class FakeGoogle:
    claims: dict[str, Any] = field(default_factory=dict)
    sign_with: rsa.RSAPrivateKey = SIGNING_KEY
    kid: str = "k1"
    token_status: int = 200
    jwks_fetches: int = 0
    token_requests: list[dict[str, list[str]]] = field(default_factory=list)

    def handler(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) == JWKS_URL:
            self.jwks_fetches += 1
            return httpx.Response(200, json={"keys": [_jwk(SIGNING_KEY, "k1")]})
        if str(request.url) == TOKEN_URL and request.method == "POST":
            self.token_requests.append(parse_qs(request.content.decode()))
            if self.token_status != 200:
                return httpx.Response(self.token_status, json={"error": "invalid_grant"})
            token = jwt.encode(
                self.claims, self.sign_with, algorithm="RS256", headers={"kid": self.kid}
            )
            return httpx.Response(200, json={"id_token": token, "access_token": "unused"})
        return httpx.Response(404)


def valid_claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    claims = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "1234567890",
        "email": "grace@example.com",
        "email_verified": True,
        "name": "Grace Hopper",
        "iat": now,
        "exp": now + 3600,
        "nonce": NONCE,
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


@pytest.fixture
def google() -> Iterator[FakeGoogle]:
    yield FakeGoogle(claims=valid_claims())


def provider(google: FakeGoogle) -> GoogleOidcProvider:
    return GoogleOidcProvider(
        client_id=CLIENT_ID,
        client_secret="test-secret",
        redirect_uri="https://app.example/api/v1/auth/google/callback",
        http=httpx.AsyncClient(transport=httpx.MockTransport(google.handler)),
    )


def test_authorization_url_uses_pkce_s256_and_binds_state_and_nonce() -> None:
    url = provider(FakeGoogle()).authorization_url(
        state="st", nonce="nn", code_challenge="cc", reauth=False
    )
    assert url.startswith(AUTHORIZE_URL + "?")
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert q["state"] == "st" and q["nonce"] == "nn"
    assert q["code_challenge"] == "cc" and q["code_challenge_method"] == "S256"
    assert q["response_type"] == "code" and q["scope"] == "openid email profile"
    assert q["client_id"] == CLIENT_ID and "max_age" not in q

    reauth = provider(FakeGoogle()).authorization_url(
        state="st", nonce="nn", code_challenge="cc", reauth=True
    )
    assert parse_qs(urlparse(reauth).query)["max_age"] == ["0"]


def test_pkce_challenge_matches_rfc_7636_example() -> None:
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_challenge(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


async def test_valid_token_yields_identity(google: FakeGoogle) -> None:
    google.claims = valid_claims(auth_time=1_700_000_000)
    identity = await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)
    assert identity.provider == "google" and identity.subject == "1234567890"
    assert identity.email == "grace@example.com" and identity.email_verified
    assert identity.display_name == "Grace Hopper"
    assert identity.auth_time is not None and int(identity.auth_time.timestamp()) == 1_700_000_000
    sent = google.token_requests[0]
    assert sent["code_verifier"] == ["v"] and sent["grant_type"] == ["authorization_code"]
    assert sent["client_secret"] == ["test-secret"]


async def test_string_email_verified_and_unverified_are_reported(google: FakeGoogle) -> None:
    google.claims = valid_claims(email_verified="true")
    assert (
        await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)
    ).email_verified
    google.claims = valid_claims(email_verified=False)
    identity = await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)
    assert not identity.email_verified  # the service refuses it; the adapter just reports


@pytest.mark.parametrize(
    "change",
    [
        {"nonce": "someone-elses-nonce"},
        {"nonce": None},
        {"aud": "another-client.apps.googleusercontent.com"},
        {"iss": "https://evil.example"},
        {"exp": int(time.time()) - 3600},
        {"iat": None},
        {"sub": None},
        {"email": None},
        {"aud": [CLIENT_ID, "other"], "azp": "other"},
    ],
)
async def test_invalid_claims_are_rejected(google: FakeGoogle, change: dict[str, Any]) -> None:
    google.claims = valid_claims(**change)
    with pytest.raises(AuthenticationError) as err:
        await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)
    assert err.value.code == "OIDC_FAILED"


async def test_token_signed_with_another_key_is_rejected(google: FakeGoogle) -> None:
    google.sign_with = OTHER_KEY  # same kid, wrong key: a forged token
    with pytest.raises(AuthenticationError):
        await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)


async def test_unknown_key_id_is_rejected(google: FakeGoogle) -> None:
    google.kid = "unknown"
    with pytest.raises(AuthenticationError):
        await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)


async def test_token_endpoint_error_is_rejected(google: FakeGoogle) -> None:
    google.token_status = 400
    with pytest.raises(AuthenticationError):
        await provider(google).exchange(code="c", code_verifier="v", nonce=NONCE)


async def test_signing_keys_are_cached(google: FakeGoogle) -> None:
    idp = provider(google)
    for _ in range(3):
        await idp.exchange(code="c", code_verifier="v", nonce=NONCE)
    assert google.jwks_fetches == 1
