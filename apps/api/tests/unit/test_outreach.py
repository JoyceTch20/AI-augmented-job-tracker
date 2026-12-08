"""Outreach domain: checks, recipients from the posting, templates, and the email bytes."""

import email
from datetime import UTC, datetime
from email import policy
from typing import Any
from uuid import uuid4

import pytest

from careerpilot.outreach.domain.context import Attachment, OutreachContext, Sender
from careerpilot.outreach.domain.messages import (
    Channel,
    Known,
    Language,
    Message,
    MessageStatus,
    RecipientSource,
    check,
    has_errors,
    unknown_details,
    valid_email,
)
from careerpilot.outreach.domain.mime import (
    MAILTO_LIMIT,
    EmailSpec,
    HeaderInjectionError,
    attachment_filename,
    build_email,
    mailto_link,
)
from careerpilot.outreach.domain.recipients import posting_addresses
from careerpilot.outreach.domain.templates import compose, format_date

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


def msg(channel: Channel = Channel.EMAIL, **kw: Any) -> Message:
    base: dict[str, Any] = {
        "id": uuid4(),
        "user_id": uuid4(),
        "application_id": uuid4(),
        "channel": channel,
        "language": Language.EN,
        "body": "Hello, a short note.",
        "status": MessageStatus.DRAFT,
        "created_at": NOW,
        "updated_at": NOW,
        "subject": "Application" if channel.is_email else None,
        "recipient_email": "talent@acme.example" if channel.is_email else None,
        "recipient_source": RecipientSource.USER if channel.is_email else None,
    }
    base.update(kw)
    return Message(**base)


def codes(m: Message, known: Known | None = None) -> dict[str, str]:
    return {i.code: i.severity.value for i in check(m, known or Known())}


def ctx(**kw: Any) -> OutreachContext:
    sender = Sender(
        first_name=kw.pop("first_name", "Dana"),
        last_name=kw.pop("last_name", "Martin"),
        headline=kw.pop("headline", None),
        email=kw.pop("email", "dana@example.com"),
        phone=kw.pop("phone", None),
        linkedin_url=kw.pop("linkedin_url", None),
        website_url=None,
    )
    base: dict[str, Any] = {
        "application_id": uuid4(),
        "application_status": "ready_to_apply",
        "submitted_at": None,
        "job_title": "Data Engineer",
        "company": "Acme",
        "posting_text": "Write to jobs@acme.example.",
        "apply_url": None,
        "sender": sender,
        "attachments": (),
    }
    base.update(kw)
    return OutreachContext(**base)


# --- checks ----------------------------------------------------------------------------------


def test_a_clean_email_only_warns_that_the_address_is_unverified() -> None:
    assert codes(msg()) == {"RECIPIENT_UNVERIFIED": "warning"}
    posting = check(msg(recipient_source=RecipientSource.POSTING), Known())
    assert "found in the job posting" in posting[0].message
    assert "verified" in posting[0].message and "Nothing has verified" in posting[0].message


@pytest.mark.parametrize(
    "address",
    [
        "a@b.example, c@d.example",
        "a@b.example\r\nBcc: x@y.example",
        "Sam <a@b.example>",
        "no-at-sign",
        "a@localhost",
        "a b@c.example",
        '"quoted"@c.example',
    ],
)
def test_recipient_must_be_one_plain_address(address: str) -> None:
    assert not valid_email(address)
    assert codes(msg(recipient_email=address))["RECIPIENT_INVALID"] == "error"


@pytest.mark.parametrize("subject", ["Hi\nBcc: x@y.example", "Hi\r\n", "Hi\u2028there", "A\x00"])
def test_subject_must_be_one_line(subject: str) -> None:
    assert codes(msg(subject=subject))["SUBJECT_INVALID"] == "error"


def test_required_fields_and_lengths() -> None:
    c = codes(msg(recipient_email=None, recipient_source=None, subject=" ", body=" "))
    assert c["RECIPIENT_REQUIRED"] == c["SUBJECT_REQUIRED"] == c["BODY_REQUIRED"] == "error"
    assert codes(msg(subject="x" * 201))["SUBJECT_TOO_LONG"] == "error"
    assert codes(msg(body="x" * 20_001))["TOO_LONG"] == "error"
    assert codes(msg(recipient_name="Sam\nBcc: x"))["NAME_INVALID"] == "error"


def test_linkedin_limits() -> None:
    note = Channel.LINKEDIN_NOTE
    assert codes(msg(note, body="x" * 200)) == {}
    assert codes(msg(note, body="x" * 201)) == {"NOTE_OVER_FREE_LIMIT": "warning"}
    assert codes(msg(note, body="x" * 301)) == {"TOO_LONG": "error"}
    assert codes(msg(Channel.LINKEDIN_MESSAGE, body="x" * 8001)) == {"TOO_LONG": "error"}
    ok = "https://www.linkedin.com/in/sam-r"
    assert codes(msg(note, linkedin_url=ok)) == {}
    for bad in (
        "http://www.linkedin.com/in/x",
        "https://evil.example/in/x",
        "https://linkedin.com/company/x",
    ):
        assert codes(msg(note, linkedin_url=bad)) == {"LINKEDIN_URL_INVALID": "error"}


def test_attachments_need_approved_documents() -> None:
    assert codes(msg(attach_documents=True))["DOCUMENTS_NOT_READY"] == "error"
    assert "DOCUMENTS_NOT_READY" not in codes(msg(attach_documents=True), Known(has_documents=True))


def test_unknown_contact_details_are_flagged() -> None:
    known = ("dana@example.com", "+33 6 12 34 56 78", "https://www.linkedin.com/in/dana")
    body = (
        "Reach me at dana@example.com, 06 12 34 56 78? No: +33 6 12 34 56 78, "
        "linkedin.com/in/dana and https://www.linkedin.com/in/dana/. "
        "Also https://portfolio.example and dana@other.example or 01 98 76 54 32."
    )
    assert unknown_details(body, known) == [
        "https://portfolio.example",
        "dana@other.example",
        "06 12 34 56 78",
        "01 98 76 54 32",
    ]
    m = msg(body=body)
    assert codes(m, Known(texts=known))["UNKNOWN_CONTACT_DETAILS"] == "warning"
    assert not has_errors(check(m, Known(texts=known)))


# --- recipients ------------------------------------------------------------------------------


def test_addresses_come_only_from_the_posting() -> None:
    text = "Apply: Jobs@Acme.example. Questions: hr@acme.example, noreply@acme.example, jobs@acme.example"
    assert posting_addresses(text, None) == ["Jobs@Acme.example", "hr@acme.example"]
    assert posting_addresses("", "mailto:talent@acme.example?subject=Hi") == ["talent@acme.example"]
    assert posting_addresses("Contact Sam Lee in HR.", "https://acme.example/apply") == []


# --- templates -------------------------------------------------------------------------------


@pytest.mark.parametrize("channel", list(Channel))
@pytest.mark.parametrize("language", list(Language))
def test_templates_use_only_what_is_known(channel: Channel, language: Language) -> None:
    sparse = ctx(first_name=None, last_name=None, email=None)
    d = compose(channel, language, sparse, recipient_name=None, attach=False)
    for text in (d.subject or "", d.body):
        assert "None" not in text and "[" not in text and "{" not in text
        assert "  " not in text
    assert ("Data Engineer" in d.body) and ("Acme" in d.body)
    assert (d.subject is None) == (not channel.is_email)
    if channel is Channel.LINKEDIN_NOTE:
        assert len(d.body) <= 200


def test_email_template_details() -> None:
    c = ctx(
        headline="Data engineer, 6 years in fintech",
        phone="+33 6 12 34 56 78",
        submitted_at=datetime(2026, 12, 1, tzinfo=UTC),
    )
    d = compose(Channel.EMAIL, Language.EN, c, recipient_name="Sam", attach=True)
    assert d.subject == "Application: Data Engineer \u2013 Dana Martin"
    assert d.body.splitlines()[:5] == [
        "Hello Sam,",
        "",
        "I am writing about the Data Engineer position at Acme.",
        "I applied on 1 December 2026 and wanted to introduce myself directly.",
        "My CV and cover letter are attached.",
    ]
    assert "In short: Data engineer, 6 years in fintech." in d.body
    assert d.body.endswith("Best regards,\nDana Martin\n+33 6 12 34 56 78\ndana@example.com")
    # Every contact detail it writes is one we know: no warning on a fresh template.
    m = msg(body=d.body, subject=d.subject)
    assert "UNKNOWN_CONTACT_DETAILS" not in codes(m, Known(texts=c.known_texts()))


def test_french_dates_and_greeting() -> None:
    assert format_date(datetime(2026, 8, 3, tzinfo=UTC), Language.FR) == "3 août 2026"
    d = compose(Channel.FOLLOW_UP, Language.FR, ctx(), recipient_name=None, attach=False)
    assert d.body.startswith("Bonjour,\n\nJe me permets de revenir vers vous")


# --- email bytes -----------------------------------------------------------------------------


def test_build_email_with_attachments() -> None:
    raw = build_email(
        EmailSpec(
            to="talent@acme.example",
            to_name="Sam Lee",
            subject="Candidature : Data Engineer \u2013 Dana Martin",
            body="Bonjour,\n\nMerci.",
            sender="dana@gmail.com",
            attachments=[("CV - Dana Martin.pdf", b"%PDF-1.7 cv")],
            date=NOW,
        )
    )
    m = email.message_from_bytes(raw, policy=policy.default)
    assert m["From"] == "dana@gmail.com" and m["To"] == "Sam Lee <talent@acme.example>"
    assert m["Subject"] == "Candidature : Data Engineer \u2013 Dana Martin"
    assert m["Date"] and m["X-Unsent"] is None
    body = m.get_body(("plain",))  # type: ignore[attr-defined]
    assert body.get_content().replace("\r\n", "\n").strip() == "Bonjour,\n\nMerci."
    (pdf,) = list(m.iter_attachments())  # type: ignore[attr-defined]
    assert pdf.get_filename() == "CV - Dana Martin.pdf" and pdf.get_content() == b"%PDF-1.7 cv"


@pytest.mark.parametrize(
    "spec",
    [
        {"subject": "Hi\r\nBcc: spy@evil.example"},
        {"to": "a@b.example\r\nBcc: spy@evil.example"},
        {"to": "a@b.example, spy@evil.example"},
        {"to_name": "Sam\nBcc: spy@evil.example"},
    ],
)
def test_build_email_refuses_header_injection(spec: dict[str, str]) -> None:
    base = {"to": "a@b.example", "subject": "Hi", "body": "x"} | spec
    with pytest.raises((HeaderInjectionError, ValueError)):
        build_email(EmailSpec(**base))


def test_eml_is_marked_unsent() -> None:
    raw = build_email(EmailSpec(to="a@b.example", subject="Hi", body="x", unsent=True))
    assert b"X-Unsent: 1" in raw and b"From:" not in raw


def test_attachment_names_and_mailto() -> None:
    assert attachment_filename("letter", Language.FR, "Dana / Martin\n") == (
        "Lettre de motivation - Dana  Martin.pdf"
    )
    assert attachment_filename("cv", Language.EN, None) == "CV.pdf"
    link = mailto_link("a@b.example", "Hi there", "Line 1\nLine 2 & more")
    assert link == "mailto:a@b.example?subject=Hi%20there&body=Line%201%0ALine%202%20%26%20more"
    assert mailto_link("a@b.example", "Hi", "x" * MAILTO_LIMIT) is None
    assert mailto_link("a@b.example, c@d.example", "Hi", "x") is None


def test_attachment_record_shape() -> None:
    a = Attachment("cv", uuid4(), uuid4(), "0" * 64)
    assert a.kind == "cv" and len(a.sha256) == 64
