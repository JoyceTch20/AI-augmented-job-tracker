"""Addresses found in the job posting. Nothing is guessed: no name patterns, no lookups."""

import re
from urllib.parse import unquote, urlsplit

from careerpilot.outreach.domain.messages import valid_email

_EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NO_REPLY = re.compile(r"^(no-?reply|do-?not-?reply|noreply|mailer-daemon)@", re.IGNORECASE)
MAX_SUGGESTIONS = 5


def posting_addresses(posting_text: str, apply_url: str | None) -> list[str]:
    found: list[str] = []
    if apply_url and apply_url.lower().startswith("mailto:"):
        target = unquote(urlsplit(apply_url).path)
        found.extend(a.strip() for a in target.split(","))
    found.extend(m.rstrip(".") for m in _EMAIL_IN_TEXT.findall(posting_text))
    out: list[str] = []
    seen: set[str] = set()
    for address in found:
        key = address.lower()
        if key in seen or not valid_email(address) or _NO_REPLY.match(address):
            continue
        seen.add(key)
        out.append(address)
    return out[:MAX_SUGGESTIONS]
