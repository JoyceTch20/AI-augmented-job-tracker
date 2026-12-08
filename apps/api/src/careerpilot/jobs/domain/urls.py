"""Which pages the app may read on the user's behalf."""

import ipaddress
import re
from urllib.parse import urlsplit

# Sites whose terms forbid automated access (ADR-0005). The user pastes the text instead.
RESTRICTED = (
    "linkedin.com",
    "indeed.com",
    "indeed.fr",
    "indeed.co.uk",
    "indeed.de",
    "glassdoor.com",
    "glassdoor.fr",
    "welcometothejungle.com",
    "apec.fr",
    "monster.com",
    "monster.fr",
)

MAX_URL_LENGTH = 2000


class UrlRefusedError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def check_url(url: str) -> str:
    """The URL if the app may fetch it; UrlRefusedError otherwise (before any network access)."""
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise UrlRefusedError("URL_INVALID", "This link is too long")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UrlRefusedError("URL_INVALID", "Enter a web address starting with https://")
    if parts.username or parts.password:
        raise UrlRefusedError("URL_INVALID", "Links with a user name or password are not accepted")
    host = parts.hostname.rstrip(".").lower()
    if is_restricted(host):
        raise UrlRefusedError(
            "SOURCE_RESTRICTED",
            "This site does not allow automated access. Copy the job description and paste it.",
        )
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if (
            host == "localhost"
            or host.endswith((".localhost", ".local", ".internal"))
            or "." not in host
        ):
            raise UrlRefusedError(
                "URL_NOT_PUBLIC", "This address is not on the public internet"
            ) from None
    else:
        if not ip.is_global:
            raise UrlRefusedError("URL_NOT_PUBLIC", "This address is not on the public internet")
    if parts.port not in (None, 80, 443):
        raise UrlRefusedError("URL_NOT_PUBLIC", "Only standard web ports are allowed")
    return url


def is_restricted(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in RESTRICTED)


def is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global


# ATS job pages, read through the board's public API rather than the page.
ATS_JOB_URL = [
    (
        "greenhouse",
        re.compile(
            r"^https://(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/([A-Za-z0-9_.-]+)/jobs/(\d+)"
        ),
    ),
    ("lever", re.compile(r"^https://jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9_.-]+)/([0-9a-f-]{36})")),
    ("ashby", re.compile(r"^https://jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)/([0-9a-f-]{36})")),
]


def ats_job(url: str) -> tuple[str, str, str] | None:
    """(kind, board token, job id) when the URL is a job page of a supported ATS."""
    for kind, pattern in ATS_JOB_URL:
        match = pattern.match(url)
        if match:
            return kind, match.group(1), match.group(2)
    return None
