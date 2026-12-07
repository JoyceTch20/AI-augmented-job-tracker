"""Brute-force protection, session management and re-authentication."""

from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from procrastinate.testing import InMemoryConnector

from careerpilot.bootstrap import build_container
from careerpilot.main import create_app
from tests.conftest import DbFixture
from tests.helpers import PASSWORD, csrf, register, unique_email

pytestmark = pytest.mark.integration


async def _login(client: AsyncClient, email: str, password: str) -> Any:
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_account_lockout_after_repeated_failures(client_factory: Any) -> None:
    owner, attacker = client_factory(), client_factory()
    email = unique_email()
    await register(owner, email)
    for _ in range(5):
        assert (await _login(attacker, email, "wrong-password-x")).status_code == 401

    locked = await _login(attacker, email, PASSWORD)  # even the right password is refused now
    assert locked.status_code == 429
    assert locked.json()["code"] == "LOGIN_TEMPORARILY_LOCKED"
    assert int(locked.headers["retry-after"]) > 0


async def test_lockout_does_not_reveal_whether_an_account_exists(client_factory: Any) -> None:
    attacker = client_factory()
    email = unique_email()  # never registered
    for _ in range(5):
        assert (await _login(attacker, email, "wrong-password-x")).status_code == 401
    assert (await _login(attacker, email, "wrong-password-x")).status_code == 429


async def test_successful_login_resets_failures(client_factory: Any) -> None:
    client = client_factory()
    email = unique_email()
    await register(client, email)
    for _ in range(4):
        await _login(client, email, "wrong-password-x")
    assert (await _login(client, email, PASSWORD)).status_code == 200
    for _ in range(4):
        await _login(client, email, "wrong-password-x")
    assert (await _login(client, email, PASSWORD)).status_code == 200


async def test_ip_rate_limit_on_login(test_db: DbFixture) -> None:
    settings = test_db.settings.model_copy(update={"ip_login_limit": 3})
    container = build_container(settings, queue_connector=InMemoryConnector())
    await container.start()
    app = create_app(container=container)
    # A distinct client address so this test's counter starts at zero.
    transport = ASGITransport(app=app, client=("203.0.113.7", 1234))
    try:
        async with AsyncClient(transport=transport, base_url="https://testserver") as c:
            codes = [
                (await _login(c, unique_email(), "whatever-pass")).status_code for _ in range(4)
            ]
        assert codes == [401, 401, 401, 429]
    finally:
        await container.stop()


async def test_session_listing_and_revocation(client_factory: Any) -> None:
    laptop, phone = client_factory(), client_factory()
    email = unique_email()
    await register(laptop, email)
    assert (await _login(phone, email, PASSWORD)).status_code == 200

    sessions = (await laptop.get("/api/v1/me/sessions")).json()
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    phone_session = next(s for s in sessions if not s["current"])

    revoke = await laptop.delete(f"/api/v1/me/sessions/{phone_session['id']}", headers=csrf(laptop))
    assert revoke.status_code == 204
    assert (await phone.get("/api/v1/me")).status_code == 401
    again = await laptop.delete(f"/api/v1/me/sessions/{phone_session['id']}", headers=csrf(laptop))
    assert again.status_code == 404


async def test_cannot_revoke_someone_elses_session(client_factory: Any) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    bob_session = (await bob.get("/api/v1/me/sessions")).json()[0]["id"]
    resp = await alice.delete(f"/api/v1/me/sessions/{bob_session}", headers=csrf(alice))
    assert resp.status_code == 404
    assert (await bob.get("/api/v1/me")).status_code == 200


async def test_revoke_other_sessions_requires_reauth(client_factory: Any) -> None:
    laptop, phone = client_factory(), client_factory()
    email = unique_email()
    await register(laptop, email)
    await _login(phone, email, PASSWORD)

    url = "/api/v1/me/sessions/revoke-others"
    denied = await laptop.post(url, headers=csrf(laptop))
    assert denied.status_code == 403 and denied.json()["code"] == "REAUTH_REQUIRED"
    wrong = await laptop.post(
        "/api/v1/auth/reauth", json={"password": "not-my-password"}, headers=csrf(laptop)
    )
    assert wrong.status_code == 401
    await laptop.post("/api/v1/auth/reauth", json={"password": PASSWORD}, headers=csrf(laptop))
    done = await laptop.post(url, headers=csrf(laptop))
    assert done.status_code == 200 and done.json() == {"revoked": 1}
    assert (await phone.get("/api/v1/me")).status_code == 401
    assert (await laptop.get("/api/v1/me")).status_code == 200
