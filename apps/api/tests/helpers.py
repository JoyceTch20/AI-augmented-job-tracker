import uuid
from typing import Any

from httpx import AsyncClient

PASSWORD = "correct horse battery staple"


def unique_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.com"


async def register(client: AsyncClient, email: str | None = None) -> dict[str, Any]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={"email": email or unique_email(), "password": PASSWORD, "display_name": "Test"},
    )
    assert resp.status_code == 201, resp.text
    data: dict[str, Any] = resp.json()
    return data


def csrf(client: AsyncClient) -> dict[str, str]:
    return {"X-CSRF-Token": client.cookies["cp_csrf"]}


async def run_jobs(client: AsyncClient) -> None:
    """Process every queued job, then return (the in-memory queue's worker does not wait)."""
    await client.container.run_worker(wait=False, install_signal_handlers=False)  # type: ignore[attr-defined]
