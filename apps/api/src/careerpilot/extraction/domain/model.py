"""Turning a CV's text into fact suggestions: runs, grounding, de-duplication, LLM cost.

Pure rules; the model call itself is behind the FactExtractor port.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from careerpilot.knowledge.domain.facts import FactKind

# Shown to the user when they consent; bump it when the wording changes materially.
CONSENT_NOTICE_VERSION = "2026-12-07"
AGENT = "agent:cv_extractor"
MAX_QUOTE_CHARS = 300


class ExtractionStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


ACTIVE = frozenset({ExtractionStatus.QUEUED, ExtractionStatus.RUNNING})


class FailureReason(StrEnum):
    """What the user is told when a run fails (no provider details)."""

    NO_CONSENT = "no_consent"
    BUDGET_EXCEEDED = "budget_exceeded"
    REFUSED = "refused"  # the model declined
    TOO_LONG = "too_long"  # output limit reached
    INVALID_OUTPUT = "invalid_output"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    NOT_CONFIGURED = "not_configured"
    TEXT_UNAVAILABLE = "text_unavailable"
    STALE = "stale"  # the worker stopped while running it
    INTERNAL = "internal"


@dataclass(frozen=True, slots=True)
class ExtractionRun:
    id: UUID
    user_id: UUID
    document_id: UUID
    version_id: UUID
    status: ExtractionStatus
    created_at: datetime
    proposed_count: int = 0
    dropped_count: int = 0
    error: str | None = None
    llm_call_id: UUID | None = None
    finished_at: datetime | None = None


# --- what the model returns, before checks ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """One fact as the model proposed it: fields, the verbatim quote it rests on, confidence."""

    kind: FactKind
    data: dict[str, Any]
    quote: str
    confidence: float
    children: list["Candidate"] = field(default_factory=list)  # achievements of an experience


# --- grounding ---------------------------------------------------------------------------------

_DASHES = dict.fromkeys((0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015, 0x2212), "-")
_QUOTES = dict.fromkeys((0x2018, 0x2019, 0x201A, 0x201B, 0x2032), "'") | dict.fromkeys(
    (0x201C, 0x201D, 0x201E, 0x201F, 0x2033), '"'
)


def normalise_for_match(text: str) -> str:
    """Compare text the way a reader would: case, width, dashes, quotes, bullets, whitespace."""
    text = unicodedata.normalize("NFKC", text).translate(_DASHES).translate(_QUOTES)
    text = re.sub(r"[•●▪‣·]", " ", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def is_grounded(quote: str, source: str) -> bool:
    """True when the quote really appears in the document text (after normalisation).

    This is the guard against invented facts: a fact whose quote is not in the CV is dropped.
    """
    needle = normalise_for_match(quote)
    return 3 <= len(needle) <= MAX_QUOTE_CHARS and needle in normalise_for_match(source)


# --- de-duplication ----------------------------------------------------------------------------


def _norm(value: Any) -> str:
    return normalise_for_match(str(value)) if value not in (None, "") else ""


def identity_key(kind: FactKind, data: dict[str, Any]) -> tuple[str, ...] | None:
    """What makes two facts of a kind "the same" for not proposing it twice."""
    match kind:
        case FactKind.EXPERIENCE:
            return (
                kind,
                _norm(data.get("company")),
                _norm(data.get("title")),
                _norm(data.get("start_ym")),
            )
        case FactKind.EDUCATION:
            return (kind, _norm(data.get("institution")), _norm(data.get("degree")))
        case FactKind.PROJECT | FactKind.SKILL | FactKind.CERTIFICATION:
            return (kind, _norm(data.get("name")))
        case FactKind.LANGUAGE:
            return (kind, _norm(data.get("language")))
        case FactKind.ACHIEVEMENT:
            return (kind, _norm(data.get("text")))
    return None


# --- cost --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float


PRICES: dict[str, Price] = {
    "claude-opus-5-5": Price(input=4.0, output=20.0, cache_read=0.20, cache_write=5.0),
    "claude-sonnet-5-5": Price(input=2.0, output=10.0, cache_read=0.10, cache_write=2.5),
    "claude-haiku-5-5": Price(input=0.10, output=0.50, cache_read=0.01, cache_write=0.125),
}


@dataclass(frozen=True, slots=True)
class LlmUsage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    request_id: str | None = None

    def cost_microusd(self) -> int:
        """Cost in millionths of a dollar. Unknown models are priced as the most expensive
        known one, so a budget can only be over-, never under-counted."""
        price = PRICES.get(self.model) or max(PRICES.values(), key=lambda p: p.output)
        dollars_per_token = (
            self.input_tokens * price.input
            + self.output_tokens * price.output
            + self.cache_read_tokens * price.cache_read
            + self.cache_write_tokens * price.cache_write
        )  # per million tokens, so this is already micro-dollars
        return round(dollars_per_token)


@dataclass(frozen=True, slots=True)
class LlmCall:
    id: UUID
    user_id: UUID
    purpose: str
    usage: LlmUsage
    outcome: str
    created_at: datetime
