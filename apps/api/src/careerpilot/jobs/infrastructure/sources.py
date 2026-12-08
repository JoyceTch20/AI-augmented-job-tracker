"""Readers for job sources: public ATS job-board APIs, and single pages the user gives.

Every source here is one we may read (ADR-0005): ATS boards publish these APIs for exactly this
use; a page the user gives is read once, only if its robots.txt allows it, and only if the site
is not one that forbids automated access.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import structlog

from careerpilot.jobs.application.ports import SourceError
from careerpilot.jobs.domain.postings import RawPosting, SourceKind, remote_mode
from careerpilot.jobs.domain.text import html_to_text, tidy
from careerpilot.jobs.domain.urls import UrlRefusedError, ats_job, check_url
from careerpilot.jobs.infrastructure.http import USER_AGENT, fetch

log = structlog.get_logger(__name__)

MAX_JOBS_PER_BOARD = 500


@dataclass(frozen=True, slots=True)
class SourceInfo:
    """What we know about a source's terms (ADR-0005: each source has a terms review date)."""

    kind: SourceKind
    name: str
    docs: str
    tos_reviewed_at: str


SOURCES = {
    SourceKind.GREENHOUSE: SourceInfo(
        SourceKind.GREENHOUSE,
        "Greenhouse job boards",
        "https://developers.greenhouse.io/job-board.html",
        "2026-12-08",
    ),
    SourceKind.LEVER: SourceInfo(
        SourceKind.LEVER,
        "Lever job postings",
        "https://github.com/lever/postings-api",
        "2026-12-08",
    ),
    SourceKind.ASHBY: SourceInfo(
        SourceKind.ASHBY,
        "Ashby job boards",
        "https://developers.ashbyhq.com/docs/public-job-posting-api",
        "2026-12-08",
    ),
}


def _date(value: Any) -> datetime | None:
    if isinstance(value, int | float):  # epoch milliseconds (Lever)
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _str(value: Any, limit: int = 300) -> str | None:
    return value.strip()[:limit] or None if isinstance(value, str) else None


# --- Greenhouse --------------------------------------------------------------------------------


def parse_greenhouse_job(job: dict[str, Any], token: str, company: str) -> RawPosting:
    location = _str((job.get("location") or {}).get("name"))
    return RawPosting(
        source=SourceKind.GREENHOUSE,
        external_id=f"{token}:{job['id']}",
        title=_str(job.get("title")) or "Untitled job",
        company=_str(job.get("company_name")) or company,
        description=html_to_text(job.get("content") or ""),
        source_url=_str(job.get("absolute_url"), 2000),
        apply_url=_str(job.get("absolute_url"), 2000),
        location=location,
        remote=remote_mode(location),
        posted_at=_date(job.get("first_published") or job.get("updated_at")),
        source_ref=token,
    )


# --- Lever -------------------------------------------------------------------------------------


def parse_lever_job(job: dict[str, Any], token: str, company: str) -> RawPosting:
    categories = job.get("categories") or {}
    parts = [job.get("description") or ""]
    for section in job.get("lists") or []:
        parts.append(f"<h3>{section.get('text', '')}</h3><ul>{section.get('content', '')}</ul>")
    parts.append(job.get("additional") or "")
    location = _str(categories.get("location"))
    workplace = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}.get(
        str(job.get("workplaceType", "")).lower()
    )
    return RawPosting(
        source=SourceKind.LEVER,
        external_id=f"{token}:{job['id']}",
        title=_str(job.get("text")) or "Untitled job",
        company=company,
        description=html_to_text("".join(parts)) or tidy(job.get("descriptionPlain") or ""),
        source_url=_str(job.get("hostedUrl"), 2000),
        apply_url=_str(job.get("applyUrl"), 2000) or _str(job.get("hostedUrl"), 2000),
        location=location,
        remote=remote_mode(workplace, location),
        employment_type=_str(categories.get("commitment"), 100),
        posted_at=_date(job.get("createdAt")),
        source_ref=token,
    )


# --- Ashby -------------------------------------------------------------------------------------


def parse_ashby_job(job: dict[str, Any], token: str, company: str) -> RawPosting:
    location = _str(job.get("location"))
    workplace = str(job.get("workplaceType") or "")
    if job.get("isRemote") and not workplace:
        workplace = "remote"
    return RawPosting(
        source=SourceKind.ASHBY,
        external_id=f"{token}:{job['id']}",
        title=_str(job.get("title")) or "Untitled job",
        company=company,
        description=html_to_text(job.get("descriptionHtml") or "")
        or tidy(job.get("descriptionPlain") or ""),
        source_url=_str(job.get("jobUrl"), 2000),
        apply_url=_str(job.get("applyUrl"), 2000) or _str(job.get("jobUrl"), 2000),
        location=location,
        remote=remote_mode(workplace, location),
        employment_type=_str(job.get("employmentType"), 100),
        posted_at=_date(job.get("publishedAt")),
        source_ref=token,
    )


# --- JSON-LD (schema.org JobPosting) on an ordinary page ---------------------------------------

_LD_JSON = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S
)


def _job_objects(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [j for n in node for j in _job_objects(n)]
    if isinstance(node, dict):
        kind = node.get("@type")
        kinds = kind if isinstance(kind, list) else [kind]
        found = [node] if "JobPosting" in kinds else []
        return found + _job_objects(node.get("@graph", []))
    return []


def _place(job: dict[str, Any]) -> str | None:
    places = job.get("jobLocation")
    places = places if isinstance(places, list) else [places] if places else []
    names = []
    for place in places:
        address = (place or {}).get("address") if isinstance(place, dict) else None
        if isinstance(address, dict):
            bits = [address.get("addressLocality"), address.get("addressCountry")]
            names.append(
                ", ".join(
                    str(b if not isinstance(b, dict) else b.get("name", "")) for b in bits if b
                )
            )
        elif isinstance(address, str):
            names.append(address)
    return _str("; ".join(n for n in names if n))


def parse_json_ld(page: str, url: str) -> RawPosting | None:
    for block in _LD_JSON.findall(page):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        for job in _job_objects(data):
            org = job.get("hiringOrganization")
            company = org.get("name") if isinstance(org, dict) else org
            location = _place(job)
            employment = job.get("employmentType")
            if isinstance(employment, list):
                employment = ", ".join(str(e) for e in employment)
            return RawPosting(
                source=SourceKind.URL,
                external_id=url,
                title=_str(job.get("title")) or "Untitled job",
                company=_str(company) or urlsplit(url).hostname or "Unknown company",
                description=html_to_text(str(job.get("description") or "")),
                source_url=url,
                apply_url=_str(job.get("url"), 2000) or url,
                location=location,
                remote=remote_mode(str(job.get("jobLocationType") or ""), location),
                employment_type=_str(employment, 100),
                posted_at=_date(job.get("datePosted")),
                source_ref=urlsplit(url).hostname,
            )
    return None


# --- the readers -------------------------------------------------------------------------------


def _board_url(kind: SourceKind, token: str, job_id: str | None = None) -> str:
    t = quote(token, safe="")
    match kind:
        case SourceKind.GREENHOUSE:
            base = f"https://boards-api.greenhouse.io/v1/boards/{t}"
            return f"{base}/jobs/{job_id}" if job_id else f"{base}/jobs?content=true"
        case SourceKind.LEVER:
            base = f"https://api.lever.co/v0/postings/{t}"
            return f"{base}/{job_id}?mode=json" if job_id else f"{base}?mode=json"
        case SourceKind.ASHBY:
            return f"https://api.ashbyhq.com/posting-api/job-board/{t}?includeCompensation=false"
    raise ValueError(kind)


Parser = Callable[[dict[str, Any], str, str], RawPosting]
PARSERS: dict[SourceKind, Parser] = {
    SourceKind.GREENHOUSE: parse_greenhouse_job,
    SourceKind.LEVER: parse_lever_job,
    SourceKind.ASHBY: parse_ashby_job,
}


class AtsReader:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def _json(self, url: str) -> Any:
        got = await fetch(self._client, url, max_bytes=20_000_000, accept="application/json")
        if got.status == 404:
            raise SourceError("SOURCE_NOT_FOUND", "No job board was found with that name")
        if got.status != 200:
            log.warning("board_unavailable", url=url, status=got.status)
            raise SourceError("SOURCE_UNAVAILABLE", "The job board could not be read just now")
        try:
            return json.loads(got.body)
        except ValueError as exc:
            raise SourceError(
                "SOURCE_UNAVAILABLE", "The job board answered with invalid data"
            ) from exc

    async def board_name(self, kind: SourceKind, token: str) -> str:
        if kind is SourceKind.GREENHOUSE:
            data = await self._json(
                f"https://boards-api.greenhouse.io/v1/boards/{quote(token, safe='')}"
            )
            return _str(data.get("name") if isinstance(data, dict) else None) or token
        await self.read_board(kind, token)  # Lever and Ashby have no separate board endpoint
        return token

    async def _jobs(self, kind: SourceKind, token: str) -> list[dict[str, Any]]:
        data = await self._json(_board_url(kind, token))
        jobs = data if kind is SourceKind.LEVER else (data or {}).get("jobs", [])
        if not isinstance(jobs, list):
            raise SourceError("SOURCE_UNAVAILABLE", "The job board answered with invalid data")
        if kind is SourceKind.ASHBY:
            jobs = [j for j in jobs if isinstance(j, dict) and j.get("isListed", True)]
        return [j for j in jobs if isinstance(j, dict) and "id" in j][:MAX_JOBS_PER_BOARD]

    async def read_board(
        self, kind: SourceKind, token: str, company: str | None = None
    ) -> list[RawPosting]:
        parse = PARSERS[kind]
        return [parse(job, token, company or token) for job in await self._jobs(kind, token)]

    async def read_job(self, kind: SourceKind, token: str, job_id: str) -> RawPosting:
        if kind is SourceKind.ASHBY:
            for job in await self._jobs(kind, token):
                if str(job["id"]) == job_id:
                    return parse_ashby_job(job, token, token)
            raise SourceError("SOURCE_NOT_FOUND", "This job is no longer listed")
        job = await self._json(_board_url(kind, token, job_id))
        if not isinstance(job, dict) or "id" not in job:
            raise SourceError("SOURCE_NOT_FOUND", "This job is no longer listed")
        return PARSERS[kind](job, token, token)


class UrlReader:
    """Reads one job page the user gave."""

    def __init__(self, client: httpx.AsyncClient, ats: AtsReader) -> None:
        self._client = client
        self._ats = ats

    async def read_url(self, url: str) -> RawPosting:
        try:
            url = check_url(url)
        except UrlRefusedError as exc:
            raise SourceError(exc.code, str(exc)) from exc
        ats = ats_job(url)
        if ats is not None:  # a job page of a supported ATS: use its API
            kind, token, job_id = ats
            posting = await self._ats.read_job(SourceKind(kind), token, job_id)
            return _as_url(posting, url)
        await self._check_robots(url)
        page = await fetch(self._client, url, accept="text/html,application/xhtml+xml")
        if page.status in (401, 403, 429):
            raise SourceError(
                "SOURCE_RESTRICTED",
                "This site did not let us read the page. Copy the job description and paste it.",
            )
        if page.status != 200 or page.content_type not in ("text/html", "application/xhtml+xml"):
            raise SourceError("PAGE_NOT_A_JOB", "This link does not lead to a readable web page")
        found = parse_json_ld(page.body.decode("utf-8", errors="replace"), page.url)
        if found is None:
            raise SourceError(
                "PAGE_NOT_A_JOB",
                "No job description was found on this page. Copy the description and paste it.",
            )
        return found

    async def _check_robots(self, url: str) -> None:
        parts = urlsplit(url)
        robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
        unavailable = SourceError(
            "SOURCE_UNAVAILABLE", "The site is not answering properly. Try again later."
        )
        try:
            got = await fetch(self._client, robots_url, max_bytes=500_000, accept="text/plain")
        except SourceError as exc:
            if exc.code in ("URL_NOT_PUBLIC", "SOURCE_RESTRICTED", "URL_INVALID"):
                raise
            # RFC 9309: robots.txt unreachable (network error, 5xx) means "assume everything
            # is disallowed".
            raise unavailable from exc
        if got.status >= 500:
            raise unavailable
        if got.status >= 400:
            return  # no robots.txt (4xx): allowed
        rules = RobotFileParser()
        rules.parse(got.body.decode("utf-8", errors="replace").splitlines())
        if not rules.can_fetch(USER_AGENT, url):
            raise SourceError(
                "ROBOTS_DISALLOWED",
                "This site asks automated tools not to read this page. Copy the job description "
                "and paste it.",
            )


def _as_url(posting: RawPosting, url: str) -> RawPosting:
    """An ATS job imported by link keeps its board identity, so a later board read matches it."""
    return posting if posting.source_url else replace(posting, source_url=url)
