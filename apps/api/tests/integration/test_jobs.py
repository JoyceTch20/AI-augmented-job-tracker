"""Job discovery through the API, against a fake web: boards, runs, dedup, imports, decisions."""

from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient

from careerpilot.jobs.application.services import JobsService
from careerpilot.shared.clock import utcnow
from tests import job_samples as js
from tests.fakes import FakeJobWeb
from tests.helpers import csrf, register, run_jobs

pytestmark = pytest.mark.integration


def jobs_service(client: AsyncClient) -> JobsService:
    return client.container.jobs  # type: ignore[attr-defined, no-any-return]


def later(client: AsyncClient, minutes: int) -> None:
    """Move the service clock forward (past the manual-search cooldown)."""
    jobs_service(client).clock = lambda: utcnow() + timedelta(minutes=minutes)


def publish_boards(web: FakeJobWeb, *gh: dict[str, Any]) -> None:
    web.add(js.GH_BOARD, {"name": "Acme Inc.", "content": ""})
    web.add(js.GH_JOBS, js.gh_jobs(*gh))
    web.add(js.LEVER_JOBS, js.LEVER)
    web.add(js.ASHBY_JOBS, js.ASHBY)


async def follow(client: AsyncClient, kind: str, token: str, expect: int = 201) -> dict[str, Any]:
    resp = await client.post(
        "/api/v1/job-boards", json={"kind": kind, "token": token}, headers=csrf(client)
    )
    assert resp.status_code == expect, resp.text
    body: dict[str, Any] = resp.json()
    return body


async def targets(client: AsyncClient, *titles: str) -> None:
    resp = await client.put(
        "/api/v1/preferences", json={"target_titles": list(titles)}, headers=csrf(client)
    )
    assert resp.status_code == 200, resp.text


async def discover(client: AsyncClient) -> dict[str, Any]:
    resp = await client.post("/api/v1/discovery/runs", headers=csrf(client))
    assert resp.status_code == 202, resp.text
    await run_jobs(client)
    runs = (await client.get("/api/v1/discovery/runs")).json()
    assert runs[0]["id"] == resp.json()["id"]
    run: dict[str, Any] = runs[0]
    return run


async def feed(client: AsyncClient, **params: Any) -> list[dict[str, Any]]:
    resp = await client.get("/api/v1/jobs", params=params)
    assert resp.status_code == 200, resp.text
    body: list[dict[str, Any]] = resp.json()
    return body


async def test_follow_boards(app_client: AsyncClient, job_web: FakeJobWeb) -> None:
    await register(app_client)
    publish_boards(job_web, js.gh_job(1, "Backend Engineer"))
    board = await follow(app_client, "greenhouse", "acme")
    assert (board["name"], board["enabled"]) == ("Acme Inc.", True)
    assert (await follow(app_client, "greenhouse", "ACME", 409))["code"] == "BOARD_EXISTS"
    assert (await follow(app_client, "greenhouse", "nobody", 404))["code"] == "SOURCE_NOT_FOUND"
    assert (await follow(app_client, "greenhouse", "../etc", 422))["code"] == "BOARD_TOKEN"
    assert (await follow(app_client, "url", "x", 422))["code"] == "SOURCE_KIND"
    await follow(app_client, "lever", "globex")

    boards = (await app_client.get("/api/v1/job-boards")).json()
    assert [b["kind"] for b in boards] == ["greenhouse", "lever"]
    resp = await app_client.patch(
        f"/api/v1/job-boards/{board['id']}", json={"enabled": False}, headers=csrf(app_client)
    )
    assert resp.json()["enabled"] is False
    resp = await app_client.delete(f"/api/v1/job-boards/{board['id']}", headers=csrf(app_client))
    assert resp.status_code == 204
    sources = (await app_client.get("/api/v1/job-sources")).json()
    assert {s["kind"] for s in sources} == {"greenhouse", "lever", "ashby"}
    assert all(s["tos_reviewed_at"] for s in sources)


async def test_discovery_filters_deduplicates_and_closes(
    app_client: AsyncClient, job_web: FakeJobWeb
) -> None:
    await register(app_client)
    assert (await app_client.post("/api/v1/discovery/runs", headers=csrf(app_client))).json()[
        "code"
    ] == "NO_BOARDS"
    publish_boards(
        job_web,
        js.gh_job(1, "Backend Engineer"),
        js.gh_job(2, "Head of Sales"),
        # The same job posted twice on the board (another id, same title and place).
        js.gh_job(3, "Backend Engineer"),
    )
    for kind, token in (("greenhouse", "acme"), ("lever", "globex"), ("ashby", "initech")):
        await follow(app_client, kind, token)
    await targets(app_client, "Backend engineer")

    run = await discover(app_client)
    assert run["status"] == "done" and run["errors"] == []
    # Fetched: 3 Greenhouse + 2 Lever + 1 listed Ashby. Sales and office jobs are filtered out.
    assert (run["fetched"], run["filtered_out"], run["new"], run["updated"]) == (6, 2, 3, 1)

    jobs = await feed(app_client)
    assert sorted((j["company"], j["title"]) for j in jobs) == [
        ("Acme", "Backend Engineer"),
        ("globex", "Senior Backend Engineer"),
        ("initech", "Backend Engineer"),
    ]
    acme = next(j for j in jobs if j["company"] == "Acme")
    assert len(acme["sources"]) == 2  # ids 1 and 3: one job, two sightings
    lever = next(j for j in jobs if j["company"] == "globex")
    assert (lever["remote"], lever["employment_type"]) == ("remote", "Full-time")
    ashby = next(j for j in jobs if j["company"] == "initech")
    assert ashby["remote"] == "hybrid"
    assert ashby["apply_url"] is None  # a javascript: link from the source is dropped

    detail = (await app_client.get(f"/api/v1/jobs/{acme['id']}")).json()
    assert js.BACKEND_TEXT in detail["description"]
    assert "alert" not in detail["description"] and "<" not in detail["description"]
    assert "- Python" in detail["description"]

    # Too soon for another manual search.
    again = await app_client.post("/api/v1/discovery/runs", headers=csrf(app_client))
    assert again.status_code == 429 and again.json()["code"] == "DISCOVERY_COOLDOWN"

    # The next day both Acme postings are gone from the board, and Lever fails.
    job_web.add(js.GH_JOBS, js.gh_jobs(js.gh_job(4, "Backend Engineer", "Lyon, France")))
    job_web.add(js.LEVER_JOBS, {"error": "down"}, status=503)
    later(app_client, 24 * 60)
    run = await discover(app_client)
    assert run["status"] == "done"
    assert run["errors"] == [{"board": "lever:globex", "code": "SOURCE_UNAVAILABLE"}]
    assert (run["new"], run["closed"]) == (1, 1)
    open_jobs = await feed(app_client)
    assert sorted(j["location"] or "" for j in open_jobs if j["company"] == "Acme") == [
        "Lyon, France"
    ]
    # Lever's posting stays open: a failed read closes nothing.
    assert any(j["company"] == "globex" for j in open_jobs)
    closed = [j for j in await feed(app_client, include_closed=True) if j["status"] == "closed"]
    assert [j["location"] for j in closed] == ["Paris, France"]
    boards = {b["kind"]: b for b in (await app_client.get("/api/v1/job-boards")).json()}
    assert boards["lever"]["last_error"] == "SOURCE_UNAVAILABLE"
    assert boards["greenhouse"]["last_count"] == 1


async def test_imports_by_link_and_text(app_client: AsyncClient, job_web: FakeJobWeb) -> None:
    await register(app_client)
    page = "https://careers.umbrella.example/jobs/data-engineer"
    job_web.add(
        "https://careers.umbrella.example/robots.txt",
        "User-agent: *\nAllow: /\n",
        content_type="text/plain",
    )
    job_web.add(page, js.JSON_LD_PAGE)

    resp = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": page}, headers=csrf(app_client)
    )
    assert resp.status_code == 201, resp.text
    job = resp.json()["job"]
    assert (job["title"], job["company"], job["location"], job["remote"]) == (
        "Data Engineer",
        "Umbrella Corp",
        "Lille, FR",
        "remote",
    )
    assert job["sources"][0]["source"] == "url"
    assert "Python & SQL" in job["description"]

    # Importing it again adds nothing.
    again = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": page}, headers=csrf(app_client)
    )
    assert again.status_code == 200 and again.json()["created"] is False

    # The same job pasted by hand joins it as a second source.
    pasted = await app_client.post(
        "/api/v1/jobs/import-text",
        json={
            "title": "Data Engineer",
            "company": "Umbrella Corp.",
            "location": "Lille, FR",
            "text": "Build pipelines with Python & SQL.\nJoin a small team in Lille that ships.",
        },
        headers=csrf(app_client),
    )
    assert pasted.status_code == 200, pasted.text
    assert pasted.json()["job"]["id"] == job["id"]
    assert {s["source"] for s in pasted.json()["job"]["sources"]} == {"url", "paste"}

    short = await app_client.post(
        "/api/v1/jobs/import-text",
        json={"title": "X", "company": "Y", "text": "too short"},
        headers=csrf(app_client),
    )
    assert short.status_code == 422 and short.json()["code"] == "TEXT_TOO_SHORT"

    hybrid = await app_client.post(
        "/api/v1/jobs/import-text",
        json={"title": "SRE", "company": "Initech", "location": "Paris (hybrid)", "text": "x" * 60},
        headers=csrf(app_client),
    )
    assert hybrid.status_code == 201 and hybrid.json()["job"]["remote"] == "hybrid"


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("https://www.linkedin.com/jobs/view/123", "SOURCE_RESTRICTED"),
        ("https://fr.indeed.com/viewjob?jk=1", "SOURCE_RESTRICTED"),
        ("http://127.0.0.1:8000/api/v1/me", "URL_NOT_PUBLIC"),
        ("http://169.254.169.254/latest/meta-data/", "URL_NOT_PUBLIC"),
        ("http://localhost/admin", "URL_NOT_PUBLIC"),
        ("file:///etc/passwd", "URL_INVALID"),
        ("https://user:pw@example.com/job", "URL_INVALID"),
    ],
)
async def test_refused_links_are_never_fetched(
    app_client: AsyncClient, job_web: FakeJobWeb, url: str, code: str
) -> None:
    await register(app_client)
    resp = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": url}, headers=csrf(app_client)
    )
    assert resp.status_code == 422, resp.text
    assert resp.json()["code"] == code
    assert job_web.requests == []


async def test_redirects_and_robots_are_respected(
    app_client: AsyncClient, job_web: FakeJobWeb
) -> None:
    await register(app_client)
    site = "https://jobs.example.org"
    job_web.add(
        f"{site}/robots.txt", "User-agent: *\nDisallow: /private/\n", content_type="text/plain"
    )
    job_web.add(f"{site}/private/job", js.JSON_LD_PAGE)
    job_web.add(f"{site}/go", "", status=302, headers={"location": "http://10.0.0.5/internal"})

    blocked = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{site}/private/job"}, headers=csrf(app_client)
    )
    assert blocked.json()["code"] == "ROBOTS_DISALLOWED"
    assert f"{site}/private/job" not in job_web.requests

    redirected = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{site}/go"}, headers=csrf(app_client)
    )
    assert redirected.json()["code"] == "URL_NOT_PUBLIC"
    assert not any("10.0.0.5" in r for r in job_web.requests)

    job_web.add(f"{site}/plain", "<html><body>No structured data here</body></html>")
    plain = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{site}/plain"}, headers=csrf(app_client)
    )
    assert plain.json()["code"] == "PAGE_NOT_A_JOB"

    # No robots.txt (404): allowed. robots.txt failing (5xx): nothing is read.
    open_site = "https://careers.initech.example"
    job_web.add(f"{open_site}/job", js.JSON_LD_PAGE)
    allowed = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{open_site}/job"}, headers=csrf(app_client)
    )
    assert allowed.status_code == 201, allowed.text
    down = "https://careers.globex.example"
    job_web.add(f"{down}/robots.txt", "oops", status=503, content_type="text/plain")
    job_web.add(f"{down}/job", js.JSON_LD_PAGE)
    refused = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{down}/job"}, headers=csrf(app_client)
    )
    assert refused.json()["code"] == "SOURCE_UNAVAILABLE"
    assert f"{down}/job" not in job_web.requests
    unreachable = "https://careers.hooli.example"
    job_web.down.add(f"{unreachable}/robots.txt")
    job_web.add(f"{unreachable}/job", js.JSON_LD_PAGE)
    refused = await app_client.post(
        "/api/v1/jobs/import-url", json={"url": f"{unreachable}/job"}, headers=csrf(app_client)
    )
    assert refused.json()["code"] == "SOURCE_UNAVAILABLE"
    assert f"{unreachable}/job" not in job_web.requests


async def test_ats_links_use_the_board_api(app_client: AsyncClient, job_web: FakeJobWeb) -> None:
    await register(app_client)
    job_web.add(
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs/7", js.gh_job(7, "Platform Engineer")
    )
    resp = await app_client.post(
        "/api/v1/jobs/import-url",
        json={"url": "https://job-boards.greenhouse.io/acme/jobs/7"},
        headers=csrf(app_client),
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["job"]["sources"][0]["source"] == "greenhouse"
    assert job_web.requests == ["https://boards-api.greenhouse.io/v1/boards/acme/jobs/7"]


async def test_decisions_and_filters(app_client: AsyncClient, job_web: FakeJobWeb) -> None:
    await register(app_client)
    publish_boards(job_web, js.gh_job(1, "Backend Engineer"), js.gh_job(2, "Data Engineer"))
    await follow(app_client, "greenhouse", "acme")
    await discover(app_client)
    backend, data = sorted(await feed(app_client), key=lambda j: j["title"])

    async def patch(job: dict[str, Any], **body: Any) -> dict[str, Any]:
        resp = await app_client.patch(
            f"/api/v1/jobs/{job['id']}", json=body, headers=csrf(app_client)
        )
        assert resp.status_code == 200, resp.text
        out: dict[str, Any] = resp.json()
        return out

    assert (await patch(backend, decision="shortlisted", starred=True))["starred"] is True
    await patch(data, decision="dismissed")
    assert [j["title"] for j in await feed(app_client, decision="shortlisted")] == [
        "Backend Engineer"
    ]
    assert [j["title"] for j in await feed(app_client, decision="dismissed")] == ["Data Engineer"]
    assert [j["title"] for j in await feed(app_client, starred=True)] == ["Backend Engineer"]
    assert [j["title"] for j in await feed(app_client, q="data")] == ["Data Engineer"]
    assert [j["title"] for j in await feed(app_client, q="%")] == []  # wildcards are literal
    assert len(await feed(app_client, source="greenhouse")) == 2
    assert await feed(app_client, source="lever") == []


async def test_daily_schedule_starts_due_users_only(
    client_factory: Any, job_web: FakeJobWeb
) -> None:
    alice, bob, carol = client_factory(), client_factory(), client_factory()
    for c in (alice, bob, carol):
        await register(c)
    publish_boards(job_web, js.gh_job(1, "Backend Engineer"))
    await follow(alice, "greenhouse", "acme")
    await follow(bob, "greenhouse", "acme")
    await discover(bob)  # bob searched a moment ago; carol follows nothing

    started = await jobs_service(alice).schedule_due()
    assert started >= 1  # other tests' users share this database
    await run_jobs(alice)
    runs = (await alice.get("/api/v1/discovery/runs")).json()
    assert [(r["trigger"], r["status"]) for r in runs] == [("scheduled", "done")]
    assert len((await bob.get("/api/v1/discovery/runs")).json()) == 1
    assert (await carol.get("/api/v1/discovery/runs")).json() == []


async def test_jobs_are_private(client_factory: Any, job_web: FakeJobWeb) -> None:
    alice, bob = client_factory(), client_factory()
    await register(alice)
    await register(bob)
    publish_boards(job_web, js.gh_job(1, "Backend Engineer"))
    board = await follow(alice, "greenhouse", "acme")
    await discover(alice)
    [job] = await feed(alice)

    assert await feed(bob) == []
    assert (await bob.get(f"/api/v1/jobs/{job['id']}")).status_code == 404
    patched = await bob.patch(
        f"/api/v1/jobs/{job['id']}", json={"decision": "dismissed"}, headers=csrf(bob)
    )
    assert patched.status_code == 404
    assert (
        await bob.delete(f"/api/v1/job-boards/{board['id']}", headers=csrf(bob))
    ).status_code == 404
    assert (await bob.get("/api/v1/job-boards")).json() == []
    assert (await bob.get("/api/v1/discovery/runs")).json() == []
    # Bob following the same board gets his own copy of the job.
    await follow(bob, "greenhouse", "acme")
    await discover(bob)
    [bobs] = await feed(bob)
    assert bobs["id"] != job["id"]
