"""Outreach messages: channels, their limits, lifecycle and the checks run before anything leaves.

Errors block a Gmail draft or a send. Warnings are shown and must not be hidden; they do not
block. Nothing here sends: sending is governance's decision and the mail module's call.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID


class Channel(StrEnum):
    EMAIL = "email"
    FOLLOW_UP = "follow_up"
    LINKEDIN_NOTE = "linkedin_note"
    LINKEDIN_MESSAGE = "linkedin_message"

    @property
    def is_email(self) -> bool:
        return self in (Channel.EMAIL, Channel.FOLLOW_UP)


class Language(StrEnum):
    EN = "en"
    FR = "fr"


class MessageStatus(StrEnum):
    DRAFT = "draft"
    AWAITING_APPROVAL = "awaiting_approval"  # locked: the approval holds this exact content
    SENDING = "sending"  # approved, the worker is sending it
    GMAIL_DRAFT = "gmail_draft"  # a copy sits in your Gmail drafts
    SENT = "sent"  # sent through Gmail after your approval
    SENT_MANUALLY = "sent_manually"  # you said you sent it yourself
    FAILED = "failed"


class RecipientSource(StrEnum):
    POSTING = "posting"  # found in the job posting
    USER = "user"  # typed by you


EDITABLE = frozenset({MessageStatus.DRAFT, MessageStatus.GMAIL_DRAFT, MessageStatus.FAILED})
LOCKED = frozenset({MessageStatus.AWAITING_APPROVAL, MessageStatus.SENDING})
SENT_STATES = frozenset({MessageStatus.SENT, MessageStatus.SENT_MANUALLY})

BODY_LIMITS = {
    Channel.EMAIL: 20_000,
    Channel.FOLLOW_UP: 20_000,
    Channel.LINKEDIN_NOTE: 300,  # LinkedIn's connection note limit
    Channel.LINKEDIN_MESSAGE: 8_000,
}
NOTE_FREE_LIMIT = 200  # free LinkedIn accounts get shorter notes
SUBJECT_LIMIT = 200
NAME_LIMIT = 200

# One address, practical RFC 5321 subset: no display name, quotes, spaces, commas or line
# breaks, so it cannot smuggle a second recipient or a header.
EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)
LINKEDIN_RE = re.compile(r"^https://([a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%-]{1,100}/?$")
_LINE_BREAKS = re.compile(r"[\r\n\u2028\u2029\x00]")

_URL_RE = re.compile(r"\b(?:https?://|www\.)[^\s<>()\"']+", re.IGNORECASE)
_EMAIL_IN_TEXT = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?<![\w])\+?\d[\d .()-]{7,}\d(?![\w])")


def valid_email(value: str) -> bool:
    return len(value) <= 254 and EMAIL_RE.fullmatch(value) is not None


def valid_linkedin(value: str) -> bool:
    return LINKEDIN_RE.fullmatch(value) is not None


@dataclass(slots=True)
class Message:
    id: UUID
    user_id: UUID
    application_id: UUID
    channel: Channel
    language: Language
    body: str
    status: MessageStatus
    created_at: datetime
    updated_at: datetime
    subject: str | None = None
    recipient_email: str | None = None
    recipient_name: str | None = None
    recipient_source: RecipientSource | None = None
    linkedin_url: str | None = None
    attach_documents: bool = False
    approval_id: UUID | None = None
    external_id: str | None = None
    sent_at: datetime | None = None
    copied_at: datetime | None = None
    last_error: str | None = None


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    severity: Severity
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class Known:
    """Contact details we can vouch for: yours, the posting's, the recipient's."""

    texts: tuple[str, ...] = ()
    has_documents: bool = False


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _norm_url(value: str) -> str:
    v = value.lower().rstrip("/.,;:!?")
    v = re.sub(r"^https?://", "", v)
    return v.removeprefix("www.")


def unknown_details(body: str, known_texts: Iterable[str]) -> list[str]:
    """Links, emails and phone numbers in the body that appear nowhere we know of."""
    corpus = " ".join(known_texts)
    corpus_lower = corpus.lower()
    corpus_urls = {_norm_url(u) for u in _URL_RE.findall(corpus)}
    corpus_digits = {_digits(p) for p in _PHONE_RE.findall(corpus)}
    found: list[str] = []
    for url in _URL_RE.findall(body):
        n = _norm_url(url)
        if n not in corpus_urls and n not in corpus_lower:
            found.append(url)
    for email in _EMAIL_IN_TEXT.findall(body):
        if email.lower() not in corpus_lower:
            found.append(email)
    for phone in _PHONE_RE.findall(body):
        if _digits(phone) not in corpus_digits:
            found.append(phone.strip())
    return list(dict.fromkeys(found))


def check(message: Message, known: Known) -> list[Issue]:
    issues: list[Issue] = []

    def add(code: str, severity: Severity, field_: str, text: str) -> None:
        issues.append(Issue(code, severity, field_, text))

    body = message.body.strip()
    limit = BODY_LIMITS[message.channel]
    if not body:
        add("BODY_REQUIRED", Severity.ERROR, "body", "Write the message first.")
    elif len(message.body) > limit:
        add(
            "TOO_LONG",
            Severity.ERROR,
            "body",
            f"{len(message.body)} characters: the limit here is {limit}.",
        )
    elif message.channel is Channel.LINKEDIN_NOTE and len(message.body) > NOTE_FREE_LIMIT:
        add(
            "NOTE_OVER_FREE_LIMIT",
            Severity.WARNING,
            "body",
            f"Over {NOTE_FREE_LIMIT} characters: free LinkedIn accounts may not fit it.",
        )

    if message.recipient_name and (
        _LINE_BREAKS.search(message.recipient_name) or len(message.recipient_name) > NAME_LIMIT
    ):
        add("NAME_INVALID", Severity.ERROR, "recipient_name", "Use a single line for the name.")

    if message.channel.is_email:
        email = message.recipient_email
        if not email:
            add("RECIPIENT_REQUIRED", Severity.ERROR, "recipient_email", "Add who it goes to.")
        elif not valid_email(email):
            add(
                "RECIPIENT_INVALID",
                Severity.ERROR,
                "recipient_email",
                "This is not a single valid email address.",
            )
        else:
            where = (
                "found in the job posting"
                if message.recipient_source is RecipientSource.POSTING
                else "entered by you"
            )
            add(
                "RECIPIENT_UNVERIFIED",
                Severity.WARNING,
                "recipient_email",
                f"This address was {where}. Nothing has verified that it reaches a person.",
            )
        subject = message.subject or ""
        if not subject.strip():
            add("SUBJECT_REQUIRED", Severity.ERROR, "subject", "Add a subject.")
        elif _LINE_BREAKS.search(subject):
            add("SUBJECT_INVALID", Severity.ERROR, "subject", "The subject must be one line.")
        elif len(subject) > SUBJECT_LIMIT:
            add(
                "SUBJECT_TOO_LONG",
                Severity.ERROR,
                "subject",
                f"Keep the subject under {SUBJECT_LIMIT} characters.",
            )
        if message.attach_documents and not known.has_documents:
            add(
                "DOCUMENTS_NOT_READY",
                Severity.ERROR,
                "attach_documents",
                "There is no approved CV and letter to attach. Approve them first or untick this.",
            )

    if message.linkedin_url and not valid_linkedin(message.linkedin_url):
        add(
            "LINKEDIN_URL_INVALID",
            Severity.ERROR,
            "linkedin_url",
            "Use a profile link like https://www.linkedin.com/in/name.",
        )

    others = unknown_details(
        message.body + " " + (message.subject or ""),
        [*known.texts, message.recipient_email or "", message.linkedin_url or ""],
    )
    if others:
        add(
            "UNKNOWN_CONTACT_DETAILS",
            Severity.WARNING,
            "body",
            "Check these: they are not in your profile or the posting: " + ", ".join(others[:5]),
        )
    return issues


def has_errors(issues: Iterable[Issue]) -> bool:
    return any(i.severity is Severity.ERROR for i in issues)
