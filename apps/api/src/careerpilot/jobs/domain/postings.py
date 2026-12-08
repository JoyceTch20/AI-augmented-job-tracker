"""Job postings, the sources they come from, and the rules for de-duplicating and filtering them.

Postings are kept per user (row-level security, like everything else); see ADR-0012.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class SourceKind(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    URL = "url"  # one page the user asked us to read
    PASTE = "paste"  # text the user pasted


BOARD_KINDS = frozenset({SourceKind.GREENHOUSE, SourceKind.LEVER, SourceKind.ASHBY})


class RemoteMode(StrEnum):
    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"
    UNKNOWN = "unknown"


class PostingStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"  # no longer listed on the board it came from


class Decision(StrEnum):
    """What the user did with a posting."""

    NEW = "new"
    SHORTLISTED = "shortlisted"
    DISMISSED = "dismissed"


@dataclass(frozen=True, slots=True)
class RawPosting:
    """A posting as a connector read it, before normalisation."""

    source: SourceKind
    external_id: str  # stable id within the source (board token + job id, URL, text hash)
    title: str
    company: str
    description: str  # plain text
    source_url: str | None = None
    apply_url: str | None = None
    location: str | None = None
    remote: RemoteMode = RemoteMode.UNKNOWN
    employment_type: str | None = None
    posted_at: datetime | None = None
    source_ref: str | None = None  # board token, or the URL's host


@dataclass(frozen=True, slots=True)
class Posting:
    id: UUID
    user_id: UUID
    title: str
    company: str
    description: str
    fingerprint: str
    simhash: int
    first_seen_at: datetime
    last_seen_at: datetime
    location: str | None = None
    remote: RemoteMode = RemoteMode.UNKNOWN
    employment_type: str | None = None
    apply_url: str | None = None
    posted_at: datetime | None = None
    status: PostingStatus = PostingStatus.OPEN
    decision: Decision = Decision.NEW
    starred: bool = False
    discovered_via: SourceKind = SourceKind.URL
    sources: list["Sighting"] = field(default_factory=list)
    # Written by matching (a summary for sorting the feed); jobs does not interpret it.
    match_score: int | None = None
    match_confidence: float | None = None


@dataclass(frozen=True, slots=True)
class Sighting:
    """Where and when a posting was seen."""

    id: UUID
    posting_id: UUID
    source: SourceKind
    external_id: str
    collected_at: datetime
    source_url: str | None = None
    source_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Board:
    """A public ATS job board the user follows."""

    id: UUID
    user_id: UUID
    kind: SourceKind
    token: str
    name: str
    enabled: bool
    created_at: datetime
    last_run_at: datetime | None = None
    last_error: str | None = None
    last_count: int | None = None


BOARD_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


# --- normalisation and de-duplication -------------------------------------------------------

_COMPANY_SUFFIX = re.compile(
    r"\b(inc|llc|ltd|limited|gmbh|sas|sa|sarl|bv|ag|plc|corp|corporation|co)\b\.?", re.I
)


def norm(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9+#]+", " ", text).strip()


def norm_company(name: str) -> str:
    return re.sub(r"\s+", " ", _COMPANY_SUFFIX.sub(" ", norm(name))).strip()


def fingerprint(company: str, title: str, location: str | None) -> str:
    """Same company, title and place: the same job, whichever source it came from."""
    key = "|".join((norm_company(company), norm(title), norm(location)))
    return hashlib.sha256(key.encode()).hexdigest()


def simhash(text: str) -> int:
    """64-bit SimHash over word 3-grams: near-identical descriptions differ in few bits."""
    words = norm(text).split()
    grams = [" ".join(words[i : i + 3]) for i in range(max(1, len(words) - 2))]
    weights = [0] * 64
    for gram in grams:
        h = int.from_bytes(hashlib.blake2b(gram.encode(), digest_size=8).digest(), "big")
        for bit in range(64):
            weights[bit] += 1 if h >> bit & 1 else -1
    value = sum(1 << bit for bit in range(64) if weights[bit] > 0)
    return value - (1 << 64) if value >= 1 << 63 else value  # fits a signed bigint


def hamming(a: int, b: int) -> int:
    return bin((a ^ b) & (2**64 - 1)).count("1")


NEAR_DUPLICATE_BITS = 3


_TITLE_NOISE = re.compile(
    r"\((?:[a-z]{1,2}\s*/\s*)+[a-z]{1,2}\)|\b[hfmwd]\s*/\s*[hfmwd](?:\s*/\s*[hfmwd])?\b", re.I
)


def norm_title(title: str) -> str:
    """Title without gender markers such as "(m/f/d)" or "H/F"."""
    return norm(_TITLE_NOISE.sub(" ", title))


def is_near_duplicate(
    a: Posting, company: str, title: str, location: str | None, text_hash: int
) -> bool:
    """The same job seen elsewhere: same company and title, same place (or no place given),
    description almost identical. Different cities stay different jobs."""
    same_place = not a.location or not location or norm(a.location) == norm(location)
    return (
        same_place
        and norm_company(a.company) == norm_company(company)
        and norm_title(a.title) == norm_title(title)
        and hamming(a.simhash, text_hash) <= NEAR_DUPLICATE_BITS
    )


# --- filtering ---------------------------------------------------------------------------------

_STOP = frozenset({"a", "an", "and", "the", "of", "in", "for", "to", "h", "f", "m", "w", "x"})


def title_matches(title: str, targets: list[str]) -> bool:
    """Keep a posting whose title has every significant word of one of the target titles.

    No targets: keep everything (the user has not said what they look for yet).
    """
    if not targets:
        return True
    words = set(norm(title).split())
    for target in targets:
        wanted = [w for w in norm(target).split() if w not in _STOP]
        if wanted and all(
            any(w == x or (len(w) > 3 and x.startswith(w)) for x in words) for w in wanted
        ):
            return True
    return False


def remote_mode(*hints: str | None) -> RemoteMode:
    text = " ".join(norm(h) for h in hints if h)
    if "hybrid" in text or "hybride" in text:
        return RemoteMode.HYBRID
    if re.search(r"\b(remote|telecommute|teletravail|full remote|work from home)\b", text):
        return RemoteMode.REMOTE
    if re.search(r"\b(onsite|on site|in office|sur site)\b", text):
        return RemoteMode.ONSITE
    return RemoteMode.UNKNOWN
