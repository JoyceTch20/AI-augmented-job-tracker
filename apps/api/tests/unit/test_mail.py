"""Token envelope encryption and the Google adapters (against a mock HTTP transport)."""

import base64
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest

from careerpilot.mail.application.ports import (
    AccessTokenRejectedError,
    MailProviderError,
    TokenRevokedError,
)
from careerpilot.mail.domain.connections import GMAIL_COMPOSE, Sealed, Tokens
from careerpilot.mail.infrastructure.crypto import (
    EnvelopeCipher,
    TokenDecryptError,
    TokenKeyError,
    parse_keys,
)
from careerpilot.mail.infrastructure.google import GmailApi, GoogleMailOAuth

KEY_A = "a:" + base64.b64encode(b"A" * 32).decode()
KEY_B = "b:" + base64.b64encode(b"B" * 32).decode()


# --- encryption ------------------------------------------------------------------------------


def test_seal_and_open_round_trip() -> None:
    cipher = EnvelopeCipher.from_spec(KEY_A)
    user = uuid4()
    sealed = cipher.seal(user, "gmail", b'{"r": "secret-refresh"}')
    assert b"secret-refresh" not in sealed.ciphertext and sealed.key_id == "a"
    assert cipher.open(user, "gmail", sealed) == b'{"r": "secret-refresh"}'
    # A fresh data key and nonce every time.
    again = cipher.seal(user, "gmail", b'{"r": "secret-refresh"}')
    assert again.ciphertext != sealed.ciphertext and again.wrapped_key != sealed.wrapped_key


def test_ciphertext_is_bound_to_user_and_provider() -> None:
    cipher = EnvelopeCipher.from_spec(KEY_A)
    user = uuid4()
    sealed = cipher.seal(user, "gmail", b"tokens")
    with pytest.raises(TokenDecryptError):
        cipher.open(uuid4(), "gmail", sealed)  # copied onto another user's row
    with pytest.raises(TokenDecryptError):
        cipher.open(user, "outlook", sealed)
    tampered = Sealed(
        sealed.ciphertext[:-1] + bytes([sealed.ciphertext[-1] ^ 1]), sealed.wrapped_key, "a"
    )
    with pytest.raises(TokenDecryptError):
        cipher.open(user, "gmail", tampered)


def test_key_rotation_reads_old_and_writes_new() -> None:
    user = uuid4()
    old = EnvelopeCipher.from_spec(KEY_A).seal(user, "gmail", b"tokens")
    rotated = EnvelopeCipher.from_spec(f"{KEY_B},{KEY_A}")
    assert rotated.open(user, "gmail", old) == b"tokens"
    assert rotated.seal(user, "gmail", b"tokens").key_id == "b"
    with pytest.raises(TokenKeyError):
        EnvelopeCipher.from_spec(KEY_B).open(user, "gmail", old)  # key a retired


@pytest.mark.parametrize(
    "spec",
    [
        "nocolon",
        "a:not-base64!!",
        "a:" + base64.b64encode(b"short").decode(),
        f"{KEY_A},{KEY_A}",
        "BAD ID:" + base64.b64encode(b"A" * 32).decode(),
    ],
)
def test_malformed_keys_are_refused(spec: str) -> None:
    with pytest.raises(TokenKeyError):
        parse_keys(spec)


def test_no_key_means_disabled() -> None:
    cipher = EnvelopeCipher.from_spec(None)
    assert not cipher.enabled
    with pytest.raises(TokenKeyError):
        cipher.seal(uuid4(), "gmail", b"x")


def test_tokens_never_print() -> None:
    assert "secret" not in repr(Tokens("secret-a", "secret-r", None))


# --- Google adapters -------------------------------------------------------------------------


class Google:
    """A scripted Google: records requests, answers from a table."""

    def __init__(self, answers: dict[str, httpx.Response]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answers[f"{request.method} {request.url.host}{request.url.path}"]

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))


def oauth(google: Google) -> GoogleMailOAuth:
    return GoogleMailOAuth(
        client_id="cid",
        client_secret="csecret",
        redirect_uri="https://app.example/api/v1/integrations/gmail/callback",
        http=google.client(),
    )


TOKEN = "POST oauth2.googleapis.com/token"
USERINFO = "GET openidconnect.googleapis.com/v1/userinfo"


def test_authorization_url_asks_for_compose_offline_with_pkce() -> None:
    url = oauth(Google({})).authorization_url(state="st", code_challenge="ch", login_hint=None)
    q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    assert q["scope"].split() == ["openid", "email", GMAIL_COMPOSE]
    assert "gmail.readonly" not in q["scope"] and "mail.google.com" not in q["scope"]
    assert (q["access_type"], q["prompt"], q["code_challenge_method"]) == (
        "offline",
        "consent",
        "S256",
    )
    assert (q["state"], q["code_challenge"]) == ("st", "ch")


async def test_exchange_reads_tokens_scopes_and_email() -> None:
    google = Google(
        {
            TOKEN: httpx.Response(
                200,
                json={
                    "access_token": "at",
                    "refresh_token": "rt",
                    "expires_in": 3599,
                    "scope": f"openid {GMAIL_COMPOSE} email",
                },
            ),
            USERINFO: httpx.Response(200, json={"email": "me@gmail.com", "email_verified": True}),
        }
    )
    grant = await oauth(google).exchange(code="c", code_verifier="v")
    assert (grant.access_token, grant.refresh_token, grant.expires_in) == ("at", "rt", 3599)
    assert GMAIL_COMPOSE in grant.scopes and grant.email == "me@gmail.com"
    form = parse_qs(google.requests[0].content.decode())
    assert form["code_verifier"] == ["v"] and form["grant_type"] == ["authorization_code"]
    assert google.requests[1].headers["authorization"] == "Bearer at"
    assert "at" not in repr(grant) and "rt" not in repr(grant)


async def test_refresh_refused_means_revoked() -> None:
    google = Google({TOKEN: httpx.Response(400, json={"error": "invalid_grant"})})
    with pytest.raises(TokenRevokedError):
        await oauth(google).refresh("rt")


async def test_other_token_errors_are_provider_errors() -> None:
    google = Google({TOKEN: httpx.Response(500, text="boom")})
    with pytest.raises(MailProviderError):
        await oauth(google).refresh("rt")


async def test_revoke_tolerates_an_already_revoked_token() -> None:
    google = Google({"POST oauth2.googleapis.com/revoke": httpx.Response(400, json={})})
    await oauth(google).revoke("rt")
    assert parse_qs(google.requests[0].content.decode()) == {"token": ["rt"]}


async def test_gmail_send_and_draft_bodies() -> None:
    answers = {
        "POST gmail.googleapis.com/gmail/v1/users/me/messages/send": httpx.Response(
            200, json={"id": "m1"}
        ),
        "POST gmail.googleapis.com/gmail/v1/users/me/drafts": httpx.Response(
            200, json={"id": "d1", "message": {"id": "x"}}
        ),
    }
    google = Google(answers)
    api = GmailApi(google.client())
    raw = b"To: a@b.example\r\nSubject: hi\r\n\r\nbody"
    assert await api.send("at", raw) == "m1"
    assert await api.create_draft("at", raw) == "d1"
    send_body: dict[str, Any] = json.loads(google.requests[0].content)
    draft_body: dict[str, Any] = json.loads(google.requests[1].content)
    assert base64.urlsafe_b64decode(send_body["raw"]) == raw
    assert base64.urlsafe_b64decode(draft_body["message"]["raw"]) == raw


async def test_gmail_401_asks_for_a_refresh() -> None:
    google = Google(
        {"POST gmail.googleapis.com/gmail/v1/users/me/messages/send": httpx.Response(401)}
    )
    with pytest.raises(AccessTokenRejectedError):
        await GmailApi(google.client()).send("old", b"x")
