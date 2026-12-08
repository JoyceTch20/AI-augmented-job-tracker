"""Job-source responses shaped like the public APIs (Greenhouse, Lever, Ashby) and a JSON-LD page."""

from typing import Any

GH_BOARD = "https://boards-api.greenhouse.io/v1/boards/acme"
GH_JOBS = "https://boards-api.greenhouse.io/v1/boards/acme/jobs?content=true"
LEVER_JOBS = "https://api.lever.co/v0/postings/globex?mode=json"
ASHBY_JOBS = "https://api.ashbyhq.com/posting-api/job-board/initech?includeCompensation=false"

BACKEND_TEXT = (
    "We are looking for a backend engineer to build our payments platform in Python and "
    "PostgreSQL. You will design APIs, own services in production and mentor others."
)


def gh_job(
    job_id: int, title: str, location: str = "Paris, France", **extra: Any
) -> dict[str, Any]:
    return {
        "id": job_id,
        "title": title,
        "location": {"name": location},
        "absolute_url": f"https://job-boards.greenhouse.io/acme/jobs/{job_id}",
        # Greenhouse returns the description HTML entity-escaped.
        "content": "&lt;p&gt;"
        + BACKEND_TEXT
        + "&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Python&lt;/li&gt;&lt;/ul&gt;"
        "&lt;script&gt;alert(1)&lt;/script&gt;",
        "first_published": "2026-12-01T09:00:00-05:00",
        "updated_at": "2026-12-02T09:00:00-05:00",
        "company_name": "Acme",
        **extra,
    }


def gh_jobs(*jobs: dict[str, Any]) -> dict[str, Any]:
    return {"jobs": list(jobs), "meta": {"total": len(jobs)}}


LEVER = [
    {
        "id": "5f1c9a1e-0000-4000-8000-000000000001",
        "text": "Senior Backend Engineer",
        "categories": {"location": "Remote - Europe", "commitment": "Full-time", "team": "Eng"},
        "description": "<div>" + BACKEND_TEXT + "</div>",
        "lists": [{"text": "Requirements", "content": "<li>5 years of Python</li>"}],
        "additional": "",
        "hostedUrl": "https://jobs.lever.co/globex/5f1c9a1e-0000-4000-8000-000000000001",
        "applyUrl": "https://jobs.lever.co/globex/5f1c9a1e-0000-4000-8000-000000000001/apply",
        "createdAt": 1764576000000,
        "workplaceType": "remote",
    },
    {
        "id": "5f1c9a1e-0000-4000-8000-000000000002",
        "text": "Office Manager",
        "categories": {"location": "Berlin", "commitment": "Full-time"},
        "description": "<p>Run our Berlin office.</p>",
        "hostedUrl": "https://jobs.lever.co/globex/5f1c9a1e-0000-4000-8000-000000000002",
        "createdAt": 1764576000000,
        "workplaceType": "onsite",
    },
]

ASHBY = {
    "apiVersion": "1",
    "jobs": [
        {
            "id": "0b7a7c55-1111-4222-8333-444455556666",
            "title": "Backend Engineer",
            "location": "Lyon",
            "isRemote": False,
            "workplaceType": "Hybrid",
            "employmentType": "FullTime",
            "descriptionHtml": "<p>" + BACKEND_TEXT + "</p>",
            "publishedAt": "2026-12-03T10:00:00Z",
            "jobUrl": "https://jobs.ashbyhq.com/initech/0b7a7c55-1111-4222-8333-444455556666",
            "applyUrl": "javascript:alert(document.cookie)",  # must never reach the browser
            "isListed": True,
        },
        {
            "id": "0b7a7c55-1111-4222-8333-444455550000",
            "title": "Unlisted role",
            "location": "Lyon",
            "descriptionHtml": "<p>x</p>",
            "jobUrl": "https://jobs.ashbyhq.com/initech/0b7a7c55-1111-4222-8333-444455550000",
            "isListed": False,
        },
    ],
}

JSON_LD_PAGE = """<!doctype html><html><head><title>Data Engineer at Umbrella</title>
<script type="application/ld+json">
{"@context": "https://schema.org", "@graph": [
  {"@type": "Organization", "name": "Umbrella"},
  {"@type": "JobPosting", "title": "Data Engineer",
   "description": "<p>Build pipelines with Python &amp; SQL.</p><p>Join a small team in Lille that ships data products every week.</p>",
   "datePosted": "2026-11-30", "employmentType": ["FULL_TIME"],
   "hiringOrganization": {"@type": "Organization", "name": "Umbrella Corp"},
   "jobLocation": {"@type": "Place", "address": {"@type": "PostalAddress",
     "addressLocality": "Lille", "addressCountry": "FR"}},
   "jobLocationType": "TELECOMMUTE"}
]}
</script></head><body><h1>Data Engineer</h1></body></html>"""
