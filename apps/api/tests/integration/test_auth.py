import pytest
from httpx import AsyncClient

from tests.helpers import PASSWORD, csrf, register, unique_email

pytestmark = pytest.mark.integration


async def test_health(app_client: AsyncClient) -> None:
    assert (await app_client.get("/api/v1/health/live")).json() == {"status": "ok"}
    ready = await app_client.get("/api/v1/health/ready")
    assert ready.status_code == 200 and ready.json()["database"] == "up"
    assert ready.headers["x-content-type-options"] == "nosniff"
    assert ready.headers["x-request-id"]


async def test_register_sets_secure_cookies_and_me(app_client: AsyncClient) -> None:
    email = unique_email()
    resp = await app_client.post(
        "/api/v1/auth/register", json={"email": email.upper(), "password": PASSWORD}
    )
    assert resp.status_code == 201
    assert resp.json()["email"] == email  # normalised
    set_cookies = resp.headers.get_list("set-cookie")
    session_cookie = next(c for c in set_cookies if c.startswith("cp_session="))
    assert "HttpOnly" in session_cookie and "Secure" in session_cookie
    assert "samesite=lax" in session_cookie.lower()
    csrf_cookie = next(c for c in set_cookies if c.startswith("cp_csrf="))
    assert "HttpOnly" not in csrf_cookie

    me = await app_client.get("/api/v1/me")
    assert me.status_code == 200 and me.json()["email"] == email
    assert me.json()["sign_in_methods"] == ["password"]


async def test_duplicate_registration_conflicts(app_client: AsyncClient) -> None:
    email = unique_email()
    await register(app_client, email)
    resp = await app_client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert resp.status_code == 409
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "EMAIL_TAKEN"


async def test_weak_password_rejected(app_client: AsyncClient) -> None:
    resp = await app_client.post(
        "/api/v1/auth/register", json={"email": unique_email(), "password": "short"}
    )
    assert resp.status_code == 422 and resp.json()["code"] == "REQUEST_INVALID"


async def test_login_logout_cycle(client_factory) -> None:  # type: ignore[no-untyped-def]
    first, second = client_factory(), client_factory()
    email = unique_email()
    await register(first, email)

    bad = await second.post("/api/v1/auth/login", json={"email": email, "password": "wrong" * 4})
    assert bad.status_code == 401 and bad.json()["code"] == "INVALID_CREDENTIALS"
    unknown = await second.post(
        "/api/v1/auth/login", json={"email": unique_email(), "password": PASSWORD}
    )
    assert unknown.status_code == 401 and unknown.json()["code"] == "INVALID_CREDENTIALS"

    ok = await second.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert ok.status_code == 200
    assert (await second.get("/api/v1/me")).status_code == 200

    # Logout requires the CSRF token.
    assert (await second.post("/api/v1/auth/logout")).status_code == 403
    out = await second.post("/api/v1/auth/logout", headers=csrf(second))
    assert out.status_code == 204


async def test_revoked_session_is_rejected(app_client: AsyncClient) -> None:
    await register(app_client)
    token = app_client.cookies["cp_session"]
    headers = csrf(app_client)
    assert (await app_client.post("/api/v1/auth/logout", headers=headers)).status_code == 204
    assert "cp_session" not in app_client.cookies  # cleared by the server
    # Replaying the old token (e.g. a stolen cookie) must fail.
    resp = await app_client.get("/api/v1/me", headers={"Cookie": f"cp_session={token}"})
    assert resp.status_code == 401 and resp.json()["code"] == "SESSION_INVALID"


async def test_unauthenticated_requests_rejected(app_client: AsyncClient) -> None:
    for path in (
        "/api/v1/me",
        "/api/v1/approvals",
        "/api/v1/settings/permissions",
        "/api/v1/me/audit",
    ):
        resp = await app_client.get(path)
        assert resp.status_code == 401, path


async def test_login_attempts_are_audited(app_client: AsyncClient) -> None:
    email = unique_email()
    await register(app_client, email)
    await app_client.post("/api/v1/auth/login", json={"email": email, "password": "wrong" * 4})
    trail = (await app_client.get("/api/v1/me/audit")).json()
    actions = [(e["action"], e["outcome"]) for e in trail]
    assert ("auth.login", "failure") in actions
    assert ("auth.register", "success") in actions
