"""What a message may draw on: the job, the application, your profile, the approved documents."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class Attachment:
    kind: str  # "cv" or "letter"
    draft_id: UUID
    version_id: UUID
    sha256: str


@dataclass(frozen=True, slots=True)
class Sender:
    first_name: str | None
    last_name: str | None
    headline: str | None
    email: str | None
    phone: str | None
    linkedin_url: str | None
    website_url: str | None

    @property
    def full_name(self) -> str | None:
        name = " ".join(x for x in (self.first_name, self.last_name) if x)
        return name or None

    def details(self) -> tuple[str, ...]:
        return tuple(x for x in (self.email, self.phone, self.linkedin_url, self.website_url) if x)


@dataclass(frozen=True, slots=True)
class OutreachContext:
    application_id: UUID
    application_status: str
    submitted_at: datetime | None
    job_title: str
    company: str
    posting_text: str  # description, plain text
    apply_url: str | None
    sender: Sender
    attachments: tuple[Attachment, ...]  # the approved CV and letter only

    def known_texts(self) -> tuple[str, ...]:
        return (*self.sender.details(), self.posting_text, self.apply_url or "")
