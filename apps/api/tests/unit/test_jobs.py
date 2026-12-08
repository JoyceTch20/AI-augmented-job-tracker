"""Jobs domain rules, source parsers and the public-only network layer."""

import httpcore
import httpx
import pytest

from careerpilot.jobs.application.ports import SourceError
from careerpilot.jobs.domain.postings import (
    Posting,
    RemoteMode,
    SourceKind,
    fingerprint,
    hamming,
    is_near_duplicate,
    norm_title,
    remote_mode,
    simhash,
    title_matches,
)
from careerpilot.jobs.domain.text import html_to_text
from careerpilot.jobs.domain.urls import UrlRefusedError, ats_job, check_url, is_public_ip
from careerpilot.jobs.infrastructure.http import NOT_PUBLIC, PublicOnlyBackend, fetch
from careerpilot.jobs.infrastructure.sources import (
    parse_ashby_job,
    parse_greenhouse_job,
    parse_json_ld,
    parse_lever_job,
)
from careerpilot.shared.clock import utcnow
from careerpilot.shared.ids import uuid7
from tests import job_samples as js

# --- text ----------------------------------------------------------------------------------------


def test_html_to_text_keeps_structure_and_drops_scripts() -> None:
    text = html_to_text(
        "<h2>About</h2><p>We build&nbsp;things.</p><ul><li>Python</li><li>SQL</li></ul>"
        "<script>steal()</script><style>p{}</style><p>Apply <b>now</b></p>"
    )
    assert text == "About\n\nWe build things.\n\n- Python\n\n- SQL\n\nApply now"


def test_html_to_text_unescapes_greenhouse_content() -> None:
    assert html_to_text("&lt;p&gt;Hello &amp;amp; welcome&lt;/p&gt;") == "Hello & welcome"


# --- identity, duplicates, filters --------------------------------------------------------------


def test_fingerprint_ignores_case_accents_and_company_suffixes() -> None:
    assert fingerprint("Acme Inc.", "Backend Engineer", "Paris") == fingerprint(
        "ACME", "backend  engineer", "paris"
    )
    assert fingerprint("Société Générale SA", "Ingénieur", None) == fingerprint(
        "societe generale", "ingenieur", ""
    )
    assert fingerprint("Acme", "Backend Engineer", "Paris") != fingerprint(
        "Acme", "Backend Engineer", "Lyon"
    )


def _posting(company: str, title: str, location: str | None, text: str) -> Posting:
    now = utcnow()
    return Posting(uuid7(), uuid7(), title, company, text, "x", simhash(text), now, now, location)


def test_near_duplicates() -> None:
    text = js.BACKEND_TEXT * 3
    a = _posting("Acme", "Backend Engineer (m/f/d)", "Paris", text)
    # A small edit moves the hash a little; a different text moves it a lot.
    edited = text.replace("mentor others", "mentor juniors")
    assert hamming(a.simhash, simhash(edited)) < hamming(a.simhash, simhash("other job " * 30))
    assert is_near_duplicate(a, "Acme Inc", "Backend Engineer", "Paris", simhash(text))
    assert is_near_duplicate(a, "Acme", "Backend Engineer H/F", None, simhash(text))
    assert not is_near_duplicate(a, "Acme", "Backend Engineer", "Lyon", simhash(text))
    assert not is_near_duplicate(a, "Acme", "Frontend Engineer", "Paris", simhash(text))
    assert not is_near_duplicate(a, "Acme", "Backend Engineer", "Paris", simhash("other job " * 30))


def test_norm_title_drops_gender_markers() -> None:
    assert norm_title("Développeur Python (H/F)") == norm_title("Developpeur python")
    assert norm_title("Engineer (m/w/d)") == "engineer"


@pytest.mark.parametrize(
    ("title", "targets", "expected"),
    [
        ("Senior Backend Engineer", ["backend engineer"], True),
        ("Backend Software Engineer", ["Backend engineer"], True),
        ("Data Engineer", ["Backend engineer", "data engineer"], True),
        ("Head of Sales", ["Backend engineer"], False),
        ("Développeur Backend", ["developpeur backend"], True),
        ("Engineering Manager", ["engineer"], True),  # prefix of a longer word
        ("Anything", [], True),
    ],
)
def test_title_filter(title: str, targets: list[str], expected: bool) -> None:
    assert title_matches(title, targets) is expected


def test_remote_mode() -> None:
    assert remote_mode("Remote - Europe") is RemoteMode.REMOTE
    assert remote_mode("Hybrid", "Paris") is RemoteMode.HYBRID
    assert remote_mode("TELECOMMUTE") is RemoteMode.REMOTE
    assert remote_mode("Paris, France") is RemoteMode.UNKNOWN


# --- URL policy ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("https://www.linkedin.com/jobs/view/1", "SOURCE_RESTRICTED"),
        ("https://linkedin.com./jobs", "SOURCE_RESTRICTED"),
        ("https://uk.indeed.com/viewjob", "SOURCE_RESTRICTED"),
        ("https://www.welcometothejungle.com/fr/companies/x/jobs/y", "SOURCE_RESTRICTED"),
        ("http://10.1.2.3/", "URL_NOT_PUBLIC"),
        ("http://[::1]/", "URL_NOT_PUBLIC"),
        ("http://[::ffff:127.0.0.1]/", "URL_NOT_PUBLIC"),
        ("http://intranet/", "URL_NOT_PUBLIC"),
        ("http://printer.local/", "URL_NOT_PUBLIC"),
        ("https://example.com:8443/", "URL_NOT_PUBLIC"),
        ("ftp://example.com/x", "URL_INVALID"),
        ("javascript:alert(1)", "URL_INVALID"),
    ],
)
def test_refused_urls(url: str, code: str) -> None:
    with pytest.raises(UrlRefusedError) as info:
        check_url(url)
    assert info.value.code == code


def test_accepted_url_and_ats_recognition() -> None:
    assert check_url(" https://careers.example.com/jobs/1 ") == "https://careers.example.com/jobs/1"
    assert ats_job("https://boards.greenhouse.io/acme/jobs/123") == ("greenhouse", "acme", "123")
    assert ats_job("https://jobs.lever.co/globex/5f1c9a1e-0000-4000-8000-000000000001/apply") == (
        "lever",
        "globex",
        "5f1c9a1e-0000-4000-8000-000000000001",
    )
    assert ats_job("https://example.com/acme/jobs/123") is None


def test_public_ip() -> None:
    assert is_public_ip("93.184.216.34")
    for address in (
        "127.0.0.1",
        "10.0.0.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "::ffff:10.0.0.1",
    ):
        assert not is_public_ip(address), address


# --- network layer -------------------------------------------------------------------------------


async def test_backend_refuses_private_addresses_at_connect_time() -> None:
    """Even if a name resolves to an internal address after the URL check (DNS rebinding)."""
    backend = PublicOnlyBackend()
    for host in ("localhost", "127.0.0.1"):
        with pytest.raises(httpcore.ConnectError, match=NOT_PUBLIC):
            await backend.connect_tcp(host, 80)


async def test_fetch_checks_each_redirect_and_caps_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/hop":
            return httpx.Response(301, headers={"location": "/big"})
        if request.url.path == "/big":
            return httpx.Response(200, content=b"x" * 2_000)
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError) as info:
        await fetch(client, "https://example.com/start")
    assert info.value.code == "URL_NOT_PUBLIC"
    with pytest.raises(SourceError) as info:
        await fetch(client, "https://example.com/hop", max_bytes=1_000)
    assert info.value.code == "PAGE_TOO_LARGE"
    got = await fetch(client, "https://example.com/hop", max_bytes=5_000)
    assert (got.url, len(got.body)) == ("https://example.com/big", 2_000)


# --- parsers -------------------------------------------------------------------------------------


def test_greenhouse_lever_ashby_parsers() -> None:
    gh = parse_greenhouse_job(js.gh_job(9, "Backend Engineer"), "acme", "Acme")
    assert (gh.source, gh.external_id, gh.company, gh.location) == (
        SourceKind.GREENHOUSE,
        "acme:9",
        "Acme",
        "Paris, France",
    )
    assert gh.posted_at is not None and gh.posted_at.utcoffset() is not None
    assert "alert" not in gh.description

    lever = parse_lever_job(js.LEVER[0], "globex", "Globex")
    assert (lever.remote, lever.employment_type) == (RemoteMode.REMOTE, "Full-time")
    assert "Requirements" in lever.description and "- 5 years of Python" in lever.description
    assert lever.posted_at is not None and lever.posted_at.year == 2025

    ashby = parse_ashby_job(js.ASHBY["jobs"][0], "initech", "Initech")
    assert (ashby.remote, ashby.employment_type) == (RemoteMode.HYBRID, "FullTime")


def test_json_ld_in_a_graph() -> None:
    posting = parse_json_ld(js.JSON_LD_PAGE, "https://careers.umbrella.example/jobs/1")
    assert posting is not None
    assert (posting.title, posting.company, posting.location) == (
        "Data Engineer",
        "Umbrella Corp",
        "Lille, FR",
    )
    assert posting.employment_type == "FULL_TIME"
    assert parse_json_ld("<html><script type='application/ld+json'>{bad json</script>", "u") is None
