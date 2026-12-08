"""Gmail connection and outreach through the API (ADR-0017), against an in-memory Google.

What these prove: tokens are encrypted and never returned; nothing is sent without an approval
of the exact email; an approval is used once; LinkedIn is copy-only; addresses are labelled by
where they came from and never called verified.
"""

import email
from email import policy
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import pytest
from httpx import AsyncClient

from tests.fakes import FakeGmail
from tests.helpers import PASSWORD, csrf, register, run_jobs
from tests.integration.test_builder import background, detail, start
from tests.integration.test_matching import DATA_JOB, paste
from tests.integration.test_tracking import app_for, approve

pytestmark = pytest.mark.integration
API = "/api/v1"
JOB_TEXT = DATA_JOB + "\nQuestions? Write to talent@fintechly.example or noreply@fintechly.example."


async def application(client: AsyncClient, *, approved: bool = True) -> dict[str, Any]:
    await register(client)
    await background(client)
    job_id = await paste(client, "Data Engineer", "Fintechly", JOB_TEXT, "Paris, France")
    draft = await start(client, job_id)
    await run_jobs(client)
    if approved:
        await approve(client, await detail(client, draft["id"]))
    return await app_for(client, job_id)


async def new_message(client: AsyncClient, app_id: str, expect: int = 201, **body: Any) -> Any:
    resp = await client.post(
        f"{API}/applications/{app_id}/outreach", json=body, headers=csrf(client)
    )
    assert resp.status_code == expect, resp.text
    return resp.json()


async def post(client: AsyncClient, path: str, expect: int = 200, **body: Any) -> Any:
    resp = await client.post(f"{API}{path}", json=body or None, headers=csrf(client))
    assert resp.status_code == expect, resp.text
    return resp.json() if resp.content else None


async def patch(client: AsyncClient, msg_id: str, expect: int = 200, **body: Any) -> Any:
    resp = await client.patch(f"{API}/outreach/{msg_id}", json=body, headers=csrf(client))
    assert resp.status_code == expect, resp.text
    return resp.json()


async def connect(client: AsyncClient, code: str = "good-code") -> str:
    """Run the browser part of the OAuth flow. Returns where we were sent back to."""
    resp = await client.get(f"{API}/integrations/gmail/connect")
    assert resp.status_code == 303, resp.text
    state = parse_qs(urlsplit(resp.headers["location"]).query)["state"][0]
    back = await client.get(
        f"{API}/integrations/gmail/callback", params={"code": code, "state": state}
    )
    assert back.status_code == 303
    return back.headers["location"]


async def decide(client: AsyncClient, approval_id: str, decision: str) -> dict[str, Any]:
    approval = (await client.get(f"{API}/approvals/{approval_id}")).json()
    return await post(
        client,
        f"/approvals/{approval_id}/decision",
        decision=decision,
        payload_sha256=approval["payload_sha256"],
    )


def codes(message: dict[str, Any]) -> dict[str, str]:
    return {i["code"]: i["severity"] for i in message["issues"]}


def parsed(raw: bytes) -> email.message.EmailMessage:
    return email.message_from_bytes(raw, policy=policy.default)  # type: ignore[return-value]


# --- without Gmail ---------------------------------------------------------------------------


async def test_email_without_gmail(app_client: AsyncClient) -> None:
    app = await application(app_client)
    found = (await app_client.get(f"{API}/applications/{app['id']}/outreach/recipients")).json()
    assert found == [{"email": "talent@fintechly.example", "source": "posting"}]  # no noreply

    m = await new_message(
        app_client,
        app["id"],
        channel="email",
        recipient_email="talent@fintechly.example",
        recipient_name="Sam",
    )
    assert m["status"] == "draft" and m["recipient_source"] == "posting"
    assert m["recipient_verified"] is False
    assert m["subject"] == "Application: Data Engineer \u2013 Dana Martin"
    assert m["body"].startswith("Hello Sam,\n\nI am writing about the Data Engineer position")
    assert "attached" in m["body"] and m["attach_documents"]
    assert m["attachments"] == ["CV - Dana Martin.pdf", "Cover letter - Dana Martin.pdf"]
    assert "[" not in m["body"]  # no placeholder left behind
    assert codes(m) == {"RECIPIENT_UNVERIFIED": "warning"}
    assert m["mailto"].startswith("mailto:talent@fintechly.example?subject=")

    # Your own address is labelled as yours, whatever the client claims.
    m = await patch(app_client, m["id"], recipient_email="sam@elsewhere.example")
    assert m["recipient_source"] == "user"

    # The .eml carries the approved PDFs and opens as an unsent draft.
    resp = await app_client.get(f"{API}/outreach/{m['id']}/eml")
    assert resp.status_code == 200 and resp.headers["cache-control"] == "no-store"
    eml = parsed(resp.content)
    assert eml["X-Unsent"] == "1" and eml["To"] == "Sam <sam@elsewhere.example>"
    names = [p.get_filename() for p in eml.iter_attachments()]
    assert names == ["CV - Dana Martin.pdf", "Cover letter - Dana Martin.pdf"]

    # Without Gmail on this server, nothing can be sent or drafted in a mailbox.
    resp = await post(app_client, f"/outreach/{m['id']}/send-request", expect=409)
    assert resp["code"] == "MAIL_NOT_CONFIGURED"

    # You sent it yourself: recorded, then locked.
    m = await post(app_client, f"/outreach/{m['id']}/sent-manually")
    assert m["status"] == "sent_manually" and m["sent_at"]
    assert (await patch(app_client, m["id"], expect=409, body="x"))["code"] == "MESSAGE_LOCKED"


async def test_checks_block_bad_messages(app_client: AsyncClient) -> None:
    app = await application(app_client, approved=False)
    m = await new_message(app_client, app["id"], channel="email")
    assert codes(m)["RECIPIENT_REQUIRED"] == "error"
    assert not m["attach_documents"]  # nothing approved to attach
    m = await patch(
        app_client,
        m["id"],
        recipient_email="a@b.example, c@d.example",
        subject="Hi\r\nBcc: spy@evil.example",
        attach_documents=True,
        body=m["body"] + "\nCall me on +33 6 12 34 56 78 or see https://evil.example/x",
    )
    c = codes(m)
    assert c["RECIPIENT_INVALID"] == "error" and c["SUBJECT_INVALID"] == "error"
    assert c["DOCUMENTS_NOT_READY"] == "error"
    assert c["UNKNOWN_CONTACT_DETAILS"] == "warning"
    resp = await app_client.get(f"{API}/outreach/{m['id']}/eml")
    assert resp.status_code == 422 and resp.json()["code"] == "MESSAGE_HAS_ERRORS"


async def test_linkedin_is_copy_only(app_client: AsyncClient) -> None:
    app = await application(app_client)
    note = await new_message(
        app_client,
        app["id"],
        channel="linkedin_note",
        recipient_name="Sam",
        recipient_email="ignored@x.example",
        linkedin_url="https://www.linkedin.com/in/sam-recruiter",
    )
    assert note["recipient_email"] is None and note["subject"] is None
    assert note["char_count"] <= 200 and note["issues"] == []
    assert note["body"].startswith(
        "Hello Sam, I am interested in the Data Engineer role at Fintechly"
    )

    long = await patch(app_client, note["id"], body="x" * 250)
    assert codes(long) == {"NOTE_OVER_FREE_LIMIT": "warning"}
    too_long = await patch(app_client, note["id"], body="x" * 301)
    assert codes(too_long) == {"TOO_LONG": "error"}
    bad = await patch(app_client, note["id"], body="Hi", linkedin_url="https://evil.example/in/x")
    assert codes(bad) == {"LINKEDIN_URL_INVALID": "error"}

    for path in ("send-request", "gmail-draft"):
        resp = await post(app_client, f"/outreach/{note['id']}/{path}", expect=422)
        assert resp["code"] == "NOT_AN_EMAIL"
    copied = await post(app_client, f"/outreach/{note['id']}/copied")
    assert copied["copied_at"] and copied["status"] == "draft"

    msg = await new_message(app_client, app["id"], channel="linkedin_message", language="fr")
    assert msg["body"].startswith("Bonjour,\n\nJe vous écris au sujet du poste de Data Engineer")
    assert msg["body"].endswith("Bien cordialement,\nDana Martin")


async def test_follow_up_uses_the_submission_date(app_client: AsyncClient) -> None:
    app = await application(app_client)
    await post(
        app_client,
        f"/applications/{app['id']}/submission",
        documents_used="approved_draft",
        submitted_at="2026-12-01T10:00:00Z",
    )
    m = await new_message(app_client, app["id"], channel="follow_up", language="fr")
    assert m["subject"] == "Suivi de ma candidature : Data Engineer"
    assert "le 1 décembre 2026" in m["body"]


# --- connecting Gmail ------------------------------------------------------------------------


async def test_connect_and_disconnect_gmail(
    gmail_client: AsyncClient, fake_gmail: FakeGmail, test_db: Any
) -> None:
    await register(gmail_client)
    status = (await gmail_client.get(f"{API}/integrations/gmail")).json()
    assert status["enabled"] and not status["connected"]

    assert await connect(gmail_client) == "/settings/integrations?gmail=connected"
    status = (await gmail_client.get(f"{API}/integrations/gmail")).json()
    assert status["connected"] and status["account_email"] == fake_gmail.account
    assert "access" not in str(status) and "refresh" not in str(status)

    # Tokens are stored encrypted: no plaintext in the row.
    conn = await asyncpg.connect(test_db.admin_dsn)
    try:
        row = await conn.fetchrow("select token_ciphertext, wrapped_key from mail_connections")
    finally:
        await conn.close()
    assert row is not None
    assert b"refresh-1" not in bytes(row["token_ciphertext"])
    assert b"access-1" not in bytes(row["token_ciphertext"])

    integrations = (await gmail_client.get(f"{API}/settings/integrations")).json()
    gmail = next(i for i in integrations if i["key"] == "gmail")
    assert gmail["state"] == "connected" and fake_gmail.account in gmail["detail"]

    resp = await gmail_client.delete(f"{API}/integrations/gmail", headers=csrf(gmail_client))
    assert resp.status_code == 204
    assert fake_gmail.revoked == ["refresh-1"]
    assert not (await gmail_client.get(f"{API}/integrations/gmail")).json()["connected"]


async def test_connect_refuses_missing_scope_and_bad_state(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    await register(gmail_client)
    fake_gmail.grant_scopes = ["openid", "email"]  # the Gmail box unticked
    assert await connect(gmail_client) == "/settings/integrations?gmail_error=SCOPE_NOT_GRANTED"
    assert fake_gmail.revoked == ["refresh-1"]
    assert not (await gmail_client.get(f"{API}/integrations/gmail")).json()["connected"]

    fake_gmail.grant_scopes.append("https://www.googleapis.com/auth/gmail.compose")
    await gmail_client.get(f"{API}/integrations/gmail/connect")
    back = await gmail_client.get(
        f"{API}/integrations/gmail/callback", params={"code": "good-code", "state": "forged"}
    )
    assert back.headers["location"].endswith("gmail_error=OAUTH_STATE_MISMATCH")
    assert not (await gmail_client.get(f"{API}/integrations/gmail")).json()["connected"]


# --- sending through approval -------------------------------------------------------------------


async def ready_email(client: AsyncClient) -> tuple[dict[str, Any], dict[str, Any]]:
    app = await application(client)
    await connect(client)
    m = await new_message(
        client, app["id"], channel="email", recipient_email="talent@fintechly.example"
    )
    return app, m


async def test_send_needs_an_approval_of_the_exact_email(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    _, m = await ready_email(gmail_client)
    m = await post(gmail_client, f"/outreach/{m['id']}/send-request")
    assert m["status"] == "awaiting_approval" and m["approval_status"] == "pending"
    assert fake_gmail.sent == []  # nothing sent yet

    approval = (await gmail_client.get(f"{API}/approvals/{m['approval_id']}")).json()
    assert approval["action"] == "email.send"
    p = approval["payload"]
    assert (p["from"], p["to"], p["subject"], p["body"]) == (
        fake_gmail.account,
        "talent@fintechly.example",
        m["subject"],
        m["body"],
    )
    assert [a["filename"] for a in p["attachments"]] == m["attachments"]
    assert all(len(a["sha256"]) == 64 for a in p["attachments"])
    assert approval["preview"]["summary"] == "Send this email to talent@fintechly.example"

    # Locked while it waits: no edit, no delete, no second request.
    assert (await patch(gmail_client, m["id"], expect=409, body="x"))["code"] == "MESSAGE_LOCKED"
    resp = await gmail_client.delete(f"{API}/outreach/{m['id']}", headers=csrf(gmail_client))
    assert resp.status_code == 409
    await post(gmail_client, f"/outreach/{m['id']}/send-request", expect=409)

    await decide(gmail_client, m["approval_id"], "approve")
    assert (await gmail_client.get(f"{API}/outreach/{m['id']}")).json()["status"] == "sending"
    await run_jobs(gmail_client)

    sent = (await gmail_client.get(f"{API}/outreach/{m['id']}")).json()
    assert sent["status"] == "sent" and sent["sent_at"] and sent["last_error"] is None
    assert sent["approval_status"] == "executed"
    assert len(fake_gmail.sent) == 1
    mail = parsed(fake_gmail.sent[0][1])
    assert mail["From"] == fake_gmail.account and mail["To"] == "talent@fintechly.example"
    assert mail["Subject"] == m["subject"] and mail["Bcc"] is None
    text = mail.get_body(("plain",)).get_content()  # type: ignore[union-attr]
    assert text.replace("\r\n", "\n").strip() == m["body"].strip()
    assert [a.get_filename() for a in mail.iter_attachments()] == m["attachments"]

    # Running the worker again sends nothing more: the approval was used once.
    await run_jobs(gmail_client)
    assert len(fake_gmail.sent) == 1
    audit = [e["action"] for e in (await gmail_client.get(f"{API}/me/audit")).json()]
    assert "outreach.sent" in audit and "approval.execute" in audit


async def test_reject_and_cancel_unlock_the_message(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    _, m = await ready_email(gmail_client)
    m = await post(gmail_client, f"/outreach/{m['id']}/send-request")
    await decide(gmail_client, m["approval_id"], "reject")
    m = (await gmail_client.get(f"{API}/outreach/{m['id']}")).json()
    assert m["status"] == "draft" and m["approval_id"] is None

    m = await post(gmail_client, f"/outreach/{m['id']}/send-request")
    approval_id = m["approval_id"]
    m = await post(gmail_client, f"/outreach/{m['id']}/cancel")
    assert m["status"] == "draft"
    assert (await gmail_client.get(f"{API}/approvals/{approval_id}")).json()["status"] == "rejected"
    await run_jobs(gmail_client)
    assert fake_gmail.sent == []


async def test_gmail_draft_allowed_or_asked(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    _, m = await ready_email(gmail_client)
    # Allowed by default once connected: straight into your Gmail drafts.
    m = await post(gmail_client, f"/outreach/{m['id']}/gmail-draft")
    assert m["status"] == "gmail_draft" and len(fake_gmail.drafts) == 1
    assert fake_gmail.sent == []

    # Editing makes it a local draft again.
    m = await patch(gmail_client, m["id"], body=m["body"] + "\nThanks.")
    assert m["status"] == "draft"

    # Choose "ask each time": now a draft needs an approval too.
    resp = await gmail_client.put(
        f"{API}/settings/permissions/email.create_draft",
        json={"mode": "ask_each_time"},
        headers=csrf(gmail_client),
    )
    assert resp.status_code == 200, resp.text
    m = await post(gmail_client, f"/outreach/{m['id']}/gmail-draft")
    assert m["status"] == "awaiting_approval"
    await decide(gmail_client, m["approval_id"], "approve")
    await run_jobs(gmail_client)
    m = (await gmail_client.get(f"{API}/outreach/{m['id']}")).json()
    assert m["status"] == "gmail_draft" and len(fake_gmail.drafts) == 2
    assert fake_gmail.sent == []

    # Sending can never be set to "allow".
    resp = await gmail_client.put(
        f"{API}/settings/permissions/email.send",
        json={"mode": "allow"},
        headers=csrf(gmail_client),
    )
    assert resp.status_code in (401, 422), resp.text


async def test_account_change_after_approval_fails_safely(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    _, m = await ready_email(gmail_client)
    m = await post(gmail_client, f"/outreach/{m['id']}/send-request")
    await decide(gmail_client, m["approval_id"], "approve")
    fake_gmail.account = "someone.else@gmail.com"
    await connect(gmail_client)  # a different mailbox replaces the first
    await run_jobs(gmail_client)
    m = (await gmail_client.get(f"{API}/outreach/{m['id']}")).json()
    assert m["status"] == "failed" and m["last_error"] == "ACCOUNT_CHANGED"
    assert fake_gmail.sent == []


async def test_tokens_refresh_and_revocation(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    fake_gmail.expires_in = None  # Google gave no expiry: refresh before the first call
    _, m = await ready_email(gmail_client)
    m = await post(gmail_client, f"/outreach/{m['id']}/gmail-draft")
    assert fake_gmail.refreshes == 1 and fake_gmail.drafts[0][0] == "refreshed-1"

    # A 401 from Gmail: refresh once and retry.
    fake_gmail.rejected_access.add("refreshed-1")
    m = await patch(gmail_client, m["id"], body=m["body"] + " ")
    m = await post(gmail_client, f"/outreach/{m['id']}/gmail-draft")
    assert m["status"] == "gmail_draft" and fake_gmail.drafts[-1][0] == "refreshed-2"

    # Access withdrawn at Google: the connection is marked expired; reconnect.
    fake_gmail.rejected_access.add("refreshed-2")
    fake_gmail.refresh_revoked = True
    m = await patch(gmail_client, m["id"], body=m["body"] + " ")
    resp = await post(gmail_client, f"/outreach/{m['id']}/gmail-draft", expect=409)
    assert resp["code"] == "MAIL_RECONNECT_REQUIRED"
    status = (await gmail_client.get(f"{API}/integrations/gmail")).json()
    assert status["status"] == "expired" and not status["connected"]


async def test_daily_send_cap(gmail_client: AsyncClient) -> None:
    _, m = await ready_email(gmail_client)
    gmail_client.container.outreach.daily_send_cap = 0  # type: ignore[attr-defined]
    resp = await post(gmail_client, f"/outreach/{m['id']}/send-request", expect=403)
    assert resp["code"] == "CAP_EXCEEDED"


async def test_deleting_the_account_revokes_gmail(
    gmail_client: AsyncClient, fake_gmail: FakeGmail
) -> None:
    await ready_email(gmail_client)
    h = csrf(gmail_client)
    await gmail_client.post(f"{API}/auth/reauth", json={"password": PASSWORD}, headers=h)
    me = (await gmail_client.get(f"{API}/me")).json()
    resp = await gmail_client.post(
        f"{API}/me/deletion", json={"confirm_email": me["email"]}, headers=h
    )
    assert resp.status_code == 204, resp.text
    assert fake_gmail.revoked == ["refresh-1"]
