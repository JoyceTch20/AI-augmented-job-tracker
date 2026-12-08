"""Build the exact email bytes (RFC 5322 / MIME) from an approved payload.

Header values are checked for line breaks here as well as by the message checks, and the
standard library refuses them too: three layers between a typed subject and a forged header.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from email import policy
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import format_datetime
from urllib.parse import quote

from careerpilot.outreach.domain.messages import Language, valid_email

_LINE_BREAKS = re.compile(r"[\r\n\u2028\u2029\x00]")
_UNSAFE_FILENAME = re.compile(r"[^\w .,()'-]+", re.UNICODE)
MAILTO_LIMIT = 1800  # browsers and mail apps cut longer mailto: links


class HeaderInjectionError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class EmailSpec:
    to: str
    subject: str
    body: str
    sender: str | None = None
    to_name: str | None = None
    attachments: Sequence[tuple[str, bytes]] = ()
    date: datetime | None = None
    unsent: bool = False  # a .eml to open as a draft in your mail app


def _header(value: str) -> str:
    if _LINE_BREAKS.search(value):
        raise HeaderInjectionError("line break in a header")
    return value


def _address(email: str, name: str | None = None) -> Address:
    if not valid_email(email):
        raise HeaderInjectionError("not a single valid address")
    local, _, domain = email.rpartition("@")
    return Address(display_name=_header(name or ""), username=local, domain=domain)


def build_email(spec: EmailSpec) -> bytes:
    msg = EmailMessage(policy=policy.SMTP)
    if spec.sender:
        msg["From"] = _address(spec.sender)
    msg["To"] = _address(spec.to, spec.to_name)
    msg["Subject"] = _header(spec.subject)
    if spec.date is not None:
        msg["Date"] = format_datetime(spec.date)
    if spec.unsent:
        msg["X-Unsent"] = "1"
    msg.set_content(spec.body, subtype="plain", charset="utf-8")
    for filename, data in spec.attachments:
        msg.add_attachment(data, maintype="application", subtype="pdf", filename=_header(filename))
    return msg.as_bytes()


def attachment_filename(kind: str, language: Language, full_name: str | None) -> str:
    label = {
        ("cv", Language.EN): "CV",
        ("cv", Language.FR): "CV",
        ("letter", Language.EN): "Cover letter",
        ("letter", Language.FR): "Lettre de motivation",
    }[(kind, language)]
    name = _UNSAFE_FILENAME.sub("", full_name or "").strip()[:80]
    return f"{label} - {name}.pdf" if name else f"{label}.pdf"


def mailto_link(to: str, subject: str, body: str) -> str | None:
    """A mailto: link for your own mail app, or None when it would be too long to work."""
    if not valid_email(to) or _LINE_BREAKS.search(subject):
        return None
    link = f"mailto:{quote(to, safe='@')}?subject={quote(subject)}&body={quote(body)}"
    return link if len(link) <= MAILTO_LIMIT else None
