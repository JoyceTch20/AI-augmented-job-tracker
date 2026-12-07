"""Sign in with Google, end to end through the API, against a fake provider."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import asyncpg
import pytest
from httpx import AsyncClient, Response

from careerpilot.identity.domain.model import ExternalIdentity
from tests.conftest import DbFixture
from tests.fakes import FakeOidcProvider
from tests.helpers import PASSWORD, csrf, register, unique_email

pytestmark = pytest.mark.integration

Factory = Callable[[], AsyncClient]
FLOW_COOKIE = "__Host-cp_oauth"  # test settings use secure cookies
PERMISSION_URL = "/api/v1/settings/permissions/people.search"


def google_identity(
    email: str | None = None,
    *,
    subject: str | None = None,
    verified: bool = True,
    auth_time: datetime | None = None,
) -> ExternalIdentity:
    return ExternalIdentity(
        provider="google",
        subject=subject or f"g-{uuid.uuid4().hex}",
        email=email or unique_email(),
        email_verified=verified,
        display_name="Grace Google",
        auth_time=auth_time,
    )


async def start(client: AsyncClient, **params: str) -> str:
    """Begin a flow; returns the state the provider would send back."""
    resp = await client.get("/api/v1/auth/google/start", params=params)
    assert resp.status_code == 303, resp.text
    assert resp.headers["location"].startswith("https://idp.example/authorize?")
    assert FLOW_COOKIE in client.cookies
    return parse_qs(urlparse(resp.headers["location"]).query)["state"][0]


async def callback(client: AsyncClient, state: str, code: str) -> Response:
    return await client.get("/api/v1/auth/google/callback", params={"state": state, "code": code})


async def sign_in(
    client: AsyncClient, fake: FakeOidcProvider, identity: ExternalIdentity, **params: str
) -> Response:
    code = uuid.uuid4().hex
    fake.identities[code] = identity
    return await callback(client, await start(client, **params), code)


def location(resp: Response) -> tuple[str, dict[str, list[str]]]:
    assert resp.status_code == 303, resp.text
    parsed = urlparse(resp.headers["location"])
    assert not parsed.scheme and not parsed.netloc, "redirects must stay on our origin"
    return parsed.path, parse_qs(parsed.query)


async def test_google_is_disabled_without_client_id(app_client: AsyncClient) -> None:
    assert (await app_client.get("/api/v1/auth/providers")).json() == {"providers": []}
    resp = await app_client.get("/api/v1/auth/google/start")
    assert resp.status_code == 404 and resp.json()["code"] == "PROVIDER_NOT_ENABLED"


async def test_first_sign_in_creates_account_and_later_ones_reuse_it(
    google_client_factory: Factory, fake_google: FakeOidcProvider, test_db: DbFixture
) -> None:
    browser = google_client_factory()
    assert (await browser.get("/api/v1/auth/providers")).json() == {"providers": ["google"]}
    identity = google_identity()

    resp = await sign_in(browser, fake_google, identity)
    assert location(resp) == ("/dashboard", {})
    assert FLOW_COOKIE not in browser.cookies  # single use
    me = (await browser.get("/api/v1/me")).json()
    assert me["email"] == identity.email and me["display_name"] == "Grace Google"
    assert me["sign_in_methods"] == ["google"]

    other_browser = google_client_factory()
    resp = await sign_in(other_browser, fake_google, identity)
    assert location(resp) == ("/dashboard", {})
    assert (await other_browser.get("/api/v1/me")).json()["id"] == me["id"]

    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        row = await conn.fetchrow(
            "select password_hash, email_verified_at from users where id = $1",
            uuid.UUID(me["id"]),
        )
        links = await conn.fetchval(
            "select count(*) from user_identities where subject = $1", identity.subject
        )
    finally:
        await conn.close()
    assert row["password_hash"] is None and row["email_verified_at"] is not None
    assert links == 1

    # A Google-only account has no password: password login must not work for it.
    resp = await browser.post(
        "/api/v1/auth/login", json={"email": identity.email, "password": PASSWORD}
    )
    assert resp.status_code == 401


async def test_existing_password_account_is_never_taken_over_by_email(
    google_client_factory: Factory, fake_google: FakeOidcProvider, test_db: DbFixture
) -> None:
    owner = google_client_factory()
    email = unique_email()
    await register(owner, email)

    attacker = google_client_factory()
    resp = await sign_in(attacker, fake_google, google_identity(email))
    assert location(resp) == ("/login", {"error": ["ACCOUNT_EXISTS"]})
    assert "cp_session" not in attacker.cookies
    assert (await attacker.get("/api/v1/me")).status_code == 401

    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        assert (
            await conn.fetchval(
                "select count(*) from user_identities where email_at_link = $1", email
            )
            == 0
        )
    finally:
        await conn.close()


async def test_unverified_google_email_is_refused(
    google_client_factory: Factory, fake_google: FakeOidcProvider
) -> None:
    browser = google_client_factory()
    resp = await sign_in(browser, fake_google, google_identity(verified=False))
    assert location(resp) == ("/login", {"error": ["EMAIL_NOT_VERIFIED"]})
    assert "cp_session" not in browser.cookies


async def test_callback_must_match_this_browsers_flow(
    google_client_factory: Factory, fake_google: FakeOidcProvider
) -> None:
    victim, attacker = google_client_factory(), google_client_factory()
    fake_google.identities["attacker-code"] = google_identity()
    attacker_state = await start(attacker)

    # Login CSRF: the attacker's callback URL opened in the victim's browser.
    resp = await callback(victim, attacker_state, "attacker-code")
    assert location(resp) == ("/login", {"error": ["OAUTH_STATE_MISMATCH"]})

    # The victim has a flow of their own, but the state is not theirs.
    await start(victim)
    resp = await callback(victim, attacker_state, "attacker-code")
    assert location(resp) == ("/login", {"error": ["OAUTH_STATE_MISMATCH"]})
    assert "cp_session" not in victim.cookies

    # The provider reporting an error (e.g. the user pressed Cancel).
    state = await start(victim)
    resp = await victim.get(
        "/api/v1/auth/google/callback", params={"state": state, "error": "access_denied"}
    )
    assert location(resp) == ("/login", {"error": ["OAUTH_DENIED"]})


async def test_callback_cannot_be_replayed(
    google_client_factory: Factory, fake_google: FakeOidcProvider
) -> None:
    browser = google_client_factory()
    fake_google.identities["code-1"] = google_identity()
    state = await start(browser)
    assert location(await callback(browser, state, "code-1"))[0] == "/dashboard"
    resp = await callback(browser, state, "code-1")
    assert location(resp) == ("/login", {"error": ["OAUTH_STATE_MISMATCH"]})


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        ("/settings/permissions", "/settings/permissions"),
        ("//evil.example/x", "/dashboard"),
        ("https://evil.example", "/dashboard"),
        ("/\\evil.example", "/dashboard"),
        ("/ok?x=https://evil.example", "/dashboard"),
    ],
)
async def test_next_path_cannot_redirect_off_site(
    google_client_factory: Factory, fake_google: FakeOidcProvider, requested: str, expected: str
) -> None:
    browser = google_client_factory()
    resp = await sign_in(browser, fake_google, google_identity(), next=requested)
    assert location(resp) == (expected, {})


async def test_google_reauth_unlocks_sensitive_changes(
    google_client_factory: Factory, fake_google: FakeOidcProvider
) -> None:
    browser = google_client_factory()
    identity = google_identity()
    await sign_in(browser, fake_google, identity)
    h = csrf(browser)

    resp = await browser.put(PERMISSION_URL, json={"mode": "allow"}, headers=h)
    assert resp.status_code == 403 and resp.json()["code"] == "REAUTH_REQUIRED"

    fresh = google_identity(identity.email, subject=identity.subject, auth_time=datetime.now(UTC))
    resp = await sign_in(browser, fake_google, fresh, intent="reauth", next="/settings/permissions")
    assert location(resp) == ("/settings/permissions", {"reauth": ["ok"]})
    assert fake_google.reauth_requests == 1
    resp = await browser.put(PERMISSION_URL, json={"mode": "allow"}, headers=h)
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("case", ["other_account", "stale_login"])
async def test_google_reauth_rejects_other_accounts_and_stale_logins(
    google_client_factory: Factory, fake_google: FakeOidcProvider, case: str
) -> None:
    browser = google_client_factory()
    identity = google_identity()
    await sign_in(browser, fake_google, identity)
    if case == "other_account":
        attempt = google_identity(auth_time=datetime.now(UTC))
    else:
        attempt = google_identity(
            identity.email,
            subject=identity.subject,
            auth_time=datetime.now(UTC) - timedelta(hours=1),
        )
    resp = await sign_in(browser, fake_google, attempt, intent="reauth", next="/settings")
    assert location(resp) == ("/settings", {"reauth_error": ["REAUTH_FAILED"]})
    resp = await browser.put(PERMISSION_URL, json={"mode": "allow"}, headers=csrf(browser))
    assert resp.status_code == 403


async def test_google_reauth_needs_a_session(
    google_client_factory: Factory, fake_google: FakeOidcProvider
) -> None:
    browser = google_client_factory()
    resp = await sign_in(browser, fake_google, google_identity(), intent="reauth")
    assert location(resp) == ("/login", {"error": ["SESSION_INVALID"]})
