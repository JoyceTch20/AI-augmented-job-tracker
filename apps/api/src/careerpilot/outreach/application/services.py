"""Outreach use cases: draft, edit, check, and hand a message to governance for Gmail.

Sending is never decided here. `request_send` asks governance, which always requires your
approval of the exact payload; the worker then runs `execute`, at most once, after you approve.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.outreach.application.ports import (
    Approvals,
    Contexts,
    EventPublisher,
    Mailbox,
    OutreachRepository,
    Pdfs,
    SendQueue,
)
from careerpilot.outreach.domain.context import Attachment, OutreachContext
from careerpilot.outreach.domain.messages import (
    EDITABLE,
    LOCKED,
    Channel,
    Issue,
    Known,
    Language,
    Message,
    MessageStatus,
    RecipientSource,
    check,
    has_errors,
)
from careerpilot.outreach.domain.mime import (
    EmailSpec,
    attachment_filename,
    build_email,
    mailto_link,
)
from careerpilot.outreach.domain.recipients import posting_addresses
from careerpilot.outreach.domain.templates import compose
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import (
    ConflictError,
    DomainError,
    NotFoundError,
    PermissionDeniedError,
    ValidationFailedError,
)
from careerpilot.shared.ids import uuid7
from careerpilot.shared.logging import get_logger

log = get_logger(__name__)

SEND = "email.send"
CREATE_DRAFT = "email.create_draft"
ACTIONS = frozenset({SEND, CREATE_DRAFT})
EXECUTE_TASK = "outreach.execute"
EVENT = "outreach.status"
DAILY_SEND_CAP = 20
# Approval states after which the message is no longer held by its approval.
_RELEASED = frozenset({"rejected", "expired"})


@dataclass(frozen=True, slots=True)
class MessageView:
    message: Message
    issues: list[Issue]
    attachments: list[str]  # file names that would be attached
    mailto: str | None
    approval_status: str | None


@dataclass(frozen=True, slots=True)
class Suggestion:
    email: str
    source: RecipientSource


@dataclass(frozen=True, slots=True)
class Fields:
    """What you may edit. None leaves a field as it is; "" clears an optional one."""

    subject: str | None = None
    body: str | None = None
    recipient_email: str | None = None
    recipient_name: str | None = None
    linkedin_url: str | None = None
    attach_documents: bool | None = None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


def _payload(m: Message) -> dict[str, Any]:
    return {"id": str(m.id), "application_id": str(m.application_id), "status": m.status.value}


@dataclass(slots=True)
class OutreachService:
    tx: TxFactory
    repo: Callable[[Tx], OutreachRepository]
    audit: Callable[[Tx], AuditLog]
    events: Callable[[Tx], EventPublisher]
    contexts: Contexts
    pdfs: Pdfs
    mailbox: Mailbox
    approvals: Approvals
    queue: SendQueue
    clock: Clock = utcnow
    daily_send_cap: int = DAILY_SEND_CAP

    # ----- reading ------------------------------------------------------------------------

    async def suggestions(self, user_id: UUID, application_id: UUID) -> list[Suggestion]:
        ctx = await self.contexts.context(user_id, application_id)
        return [
            Suggestion(a, RecipientSource.POSTING)
            for a in posting_addresses(ctx.posting_text, ctx.apply_url)
        ]

    async def list_messages(
        self, user_id: UUID, application_id: UUID | None, limit: int = 100
    ) -> list[Message]:
        if application_id is not None:
            await self.contexts.context(user_id, application_id)  # 404 when not yours
        async with self.tx(user_id) as tx:
            return await self.repo(tx).list_messages(application_id, limit)

    async def view(self, user_id: UUID, message_id: UUID) -> MessageView:
        message = await self._get(user_id, message_id)
        ctx = await self.contexts.context(user_id, message.application_id)
        approval_status = None
        if message.approval_id is not None:
            info = await self.approvals.info(user_id, message.approval_id)
            approval_status = info.status if info else None
        mailto = None
        if message.channel.is_email and message.recipient_email:
            mailto = mailto_link(message.recipient_email, message.subject or "", message.body)
        return MessageView(
            message=message,
            issues=self._check(message, ctx),
            attachments=[a for a, _ in self._attachment_names(message, ctx)],
            mailto=mailto,
            approval_status=approval_status,
        )

    async def sends_in_last_day(self, user_id: UUID) -> int:
        async with self.tx(user_id) as tx:
            return await self.repo(tx).sends_since(self.clock() - timedelta(days=1))

    async def within_send_cap(self, user_id: UUID) -> bool:
        return await self.sends_in_last_day(user_id) < self.daily_send_cap

    # ----- writing ------------------------------------------------------------------------

    async def create(
        self,
        user_id: UUID,
        application_id: UUID,
        *,
        channel: Channel,
        language: Language,
        recipient_email: str | None = None,
        recipient_name: str | None = None,
        linkedin_url: str | None = None,
    ) -> Message:
        ctx = await self.contexts.context(user_id, application_id)
        email = _clean(recipient_email) if channel.is_email else None
        name = _clean(recipient_name)
        attach = channel is Channel.EMAIL and bool(ctx.attachments)
        draft = compose(channel, language, ctx, recipient_name=name, attach=attach)
        now = self.clock()
        message = Message(
            id=uuid7(),
            user_id=user_id,
            application_id=application_id,
            channel=channel,
            language=language,
            body=draft.body,
            subject=draft.subject,
            status=MessageStatus.DRAFT,
            created_at=now,
            updated_at=now,
            recipient_email=email,
            recipient_name=name,
            recipient_source=self._source(email, ctx),
            linkedin_url=_clean(linkedin_url) if not channel.is_email else None,
            attach_documents=attach,
        )
        async with self.tx(user_id) as tx:
            await self.repo(tx).add(message)
            await self._audit(tx, message, "outreach.drafted", {"channel": channel.value})
            await self.events(tx).publish(user_id, EVENT, _payload(message))
        return message

    async def edit(self, user_id: UUID, message_id: UUID, fields_: Fields) -> Message:
        ctx: OutreachContext | None = None
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await self._load(repo, message_id, lock=True)
            if m.status not in EDITABLE:
                raise ConflictError(
                    "This message is waiting for approval or was sent. Cancel the request first.",
                    code="MESSAGE_LOCKED",
                )
            if fields_.recipient_email is not None:
                if not m.channel.is_email:
                    raise ValidationFailedError("LinkedIn messages have no email address")
                ctx = ctx or await self.contexts.context(user_id, m.application_id)
                m.recipient_email = _clean(fields_.recipient_email)
                m.recipient_source = self._source(m.recipient_email, ctx)
            if fields_.subject is not None:
                if not m.channel.is_email:
                    raise ValidationFailedError("LinkedIn messages have no subject")
                m.subject = fields_.subject
            if fields_.body is not None:
                m.body = fields_.body
            if fields_.recipient_name is not None:
                m.recipient_name = _clean(fields_.recipient_name)
            if fields_.linkedin_url is not None:
                if m.channel.is_email:
                    raise ValidationFailedError("A profile link is only for LinkedIn messages")
                m.linkedin_url = _clean(fields_.linkedin_url)
            if fields_.attach_documents is not None:
                m.attach_documents = fields_.attach_documents and m.channel.is_email
            # Any edit makes it a local draft again: a Gmail copy, if any, is now out of date.
            m.status, m.external_id, m.last_error = MessageStatus.DRAFT, None, None
            m.approval_id = None
            m.updated_at = self.clock()
            await repo.save(m)
            await self.events(tx).publish(user_id, EVENT, _payload(m))
        return m

    async def delete(self, user_id: UUID, message_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await self._load(repo, message_id, lock=True)
            if m.status in LOCKED:
                raise ConflictError(
                    "Cancel the approval request before deleting.", code="MESSAGE_LOCKED"
                )
            await repo.delete(message_id)
            await self._audit(tx, m, "outreach.deleted", {})

    async def mark_copied(self, user_id: UUID, message_id: UUID) -> Message:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await self._load(repo, message_id, lock=True)
            m.copied_at = m.updated_at = self.clock()
            await repo.save(m)
        return m

    async def mark_sent_manually(
        self, user_id: UUID, message_id: UUID, sent_at: datetime | None = None
    ) -> Message:
        now = self.clock()
        when = sent_at or now
        if when > now + timedelta(minutes=5):
            raise ValidationFailedError("The date is in the future", code="DATE_IN_FUTURE")
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await self._load(repo, message_id, lock=True)
            if m.status not in EDITABLE:
                raise ConflictError("This message is locked or already sent", code="MESSAGE_LOCKED")
            m.status, m.sent_at, m.updated_at = MessageStatus.SENT_MANUALLY, when, now
            await repo.save(m)
            await self._audit(tx, m, "outreach.marked_sent", {"channel": m.channel.value})
            await self.events(tx).publish(user_id, EVENT, _payload(m))
        return m

    async def eml(self, user_id: UUID, message_id: UUID) -> tuple[str, bytes]:
        """The email as a .eml file to open in your own mail app, attachments included."""
        m = await self._get(user_id, message_id)
        if not m.channel.is_email:
            raise ValidationFailedError("Only emails can be downloaded", code="NOT_AN_EMAIL")
        ctx = await self.contexts.context(user_id, m.application_id)
        self._require_no_errors(m, ctx)
        files = [
            (name, await self.pdfs.read(user_id, a)) for name, a in self._attachment_names(m, ctx)
        ]
        raw = build_email(
            EmailSpec(
                to=m.recipient_email or "",
                to_name=m.recipient_name,
                subject=m.subject or "",
                body=m.body,
                sender=ctx.sender.email,
                attachments=files,
                unsent=True,
            )
        )
        return f"message-{m.id}.eml", raw

    # ----- Gmail, through governance -----------------------------------------------------------

    async def create_gmail_draft(self, user_id: UUID, message_id: UUID) -> MessageView:
        return await self._hand_off(user_id, message_id, CREATE_DRAFT)

    async def request_send(self, user_id: UUID, message_id: UUID) -> MessageView:
        return await self._hand_off(user_id, message_id, SEND)

    async def _hand_off(self, user_id: UUID, message_id: UUID, action: str) -> MessageView:
        m = await self._get(user_id, message_id)
        if not m.channel.is_email:
            raise ValidationFailedError(
                "LinkedIn messages are copied, never sent by CareerPilot", code="NOT_AN_EMAIL"
            )
        if m.status not in EDITABLE:
            raise ConflictError("This message is locked or already sent", code="MESSAGE_LOCKED")
        ctx = await self.contexts.context(user_id, m.application_id)
        issues = self._check(m, ctx)
        if has_errors(issues):
            raise ValidationFailedError(
                "Fix the errors shown on the message first", code="MESSAGE_HAS_ERRORS"
            )
        if not self.mailbox.enabled:
            raise ConflictError("Gmail is not set up on this server", code="MAIL_NOT_CONFIGURED")
        payload = await self._email_payload(user_id, m, ctx, action)
        outcome = await self.approvals.authorize(
            user_id, action, payload, preview=self._preview(payload, action), gates_passed=True
        )
        if outcome.kind == "deny":
            code = outcome.reason or "DENIED"
            raise PermissionDeniedError(
                _DENY_TEXT.get(code, "This action is not allowed"), code=code
            )
        if outcome.kind == "allow":
            # Only drafts may be allowed without asking: governance never allows a send.
            if action != CREATE_DRAFT:
                raise PermissionDeniedError(
                    "Sending always needs your approval", code="POLICY_DENY"
                )
            external_id = await self._run(user_id, action, payload)
            await self._finish(user_id, m.id, action, external_id=external_id, error=None)
            return await self.view(user_id, m.id)
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            locked = await self._load(repo, m.id, lock=True)
            if locked.updated_at != m.updated_at or locked.status not in EDITABLE:
                # Edited between the check and the lock: the approval no longer matches.
                raise ConflictError("The message changed. Try again.", code="MESSAGE_CHANGED")
            locked.status, locked.approval_id = MessageStatus.AWAITING_APPROVAL, outcome.approval_id
            locked.updated_at = self.clock()
            await repo.save(locked)
            await self._audit(tx, locked, "outreach.approval_requested", {"action": action})
            await self.events(tx).publish(user_id, EVENT, _payload(locked))
        return await self.view(user_id, m.id)

    async def cancel(self, user_id: UUID, message_id: UUID) -> Message:
        """Withdraw a pending approval request (or release an expired one)."""
        m = await self._get(user_id, message_id)
        if m.status is not MessageStatus.AWAITING_APPROVAL or m.approval_id is None:
            raise ConflictError("Nothing is waiting for approval", code="NOT_AWAITING_APPROVAL")
        info = await self.approvals.info(user_id, m.approval_id)
        if info is not None and info.status == "pending":
            await self.approvals.reject(user_id, m.approval_id, info.payload_sha256)
        elif info is not None and info.status not in _RELEASED:
            raise ConflictError("It was already approved", code="ALREADY_APPROVED")
        await self._release(user_id, m.approval_id)
        return await self._get(user_id, message_id)

    async def on_approval_decided(
        self, user_id: UUID, approval_id: UUID, action: str, approved: bool
    ) -> None:
        """Governance listener. Approved: queue the call. Rejected: unlock the message."""
        if action not in ACTIONS:
            return
        if not approved:
            await self._release(user_id, approval_id)
            return
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await repo.for_approval(approval_id, lock=True)
            if m is None or m.status is not MessageStatus.AWAITING_APPROVAL:
                return
            m.status, m.updated_at = MessageStatus.SENDING, self.clock()
            await repo.save(m)
            await self.events(tx).publish(user_id, EVENT, _payload(m))
        await self.queue.execute(user_id, approval_id)

    async def execute(self, user_id: UUID, approval_id: UUID) -> None:
        """Worker: run the approved action once, with exactly the approved payload."""
        async with self.tx(user_id) as tx:
            m = await self.repo(tx).for_approval(approval_id)
        if m is None or m.status is not MessageStatus.SENDING:
            log.warning("outreach_execute_skipped", approval_id=str(approval_id))
            return
        action = SEND
        result: dict[str, Any] = {}
        error: str | None = None
        try:

            async def executor(payload: Mapping[str, Any]) -> dict[str, Any]:
                nonlocal action
                action = str(payload["action"])
                return {"id": await self._run(user_id, action, dict(payload))}

            result = await self.approvals.execute(user_id, approval_id, executor)
        except DomainError as exc:
            error = exc.code
        except Exception:
            log.exception("outreach_execute_failed", approval_id=str(approval_id))
            error = "SEND_FAILED"
        await self._finish(
            user_id, m.id, action, external_id=result.get("id") if not error else None, error=error
        )

    # ----- internals ----------------------------------------------------------------------

    async def _run(self, user_id: UUID, action: str, payload: Mapping[str, Any]) -> str:
        """Rebuild the email from the payload and make the Gmail call."""
        account = await self.mailbox.account_email(user_id)
        if payload["from"] != account:
            raise ConflictError(
                "The connected Gmail account changed since you approved", code="ACCOUNT_CHANGED"
            )
        files: list[tuple[str, bytes]] = []
        for a in payload["attachments"]:
            attachment = Attachment(
                kind=str(a["kind"]),
                draft_id=UUID(str(a["draft_id"])),
                version_id=UUID(str(a["version_id"])),
                sha256=str(a["sha256"]),
            )
            files.append((str(a["filename"]), await self.pdfs.read(user_id, attachment)))
        raw = build_email(
            EmailSpec(
                to=str(payload["to"]),
                to_name=payload.get("to_name"),
                subject=str(payload["subject"]),
                body=str(payload["body"]),
                sender=account,
                attachments=files,
                date=self.clock(),
            )
        )
        if action == SEND:
            return await self.mailbox.send(user_id, raw)
        return await self.mailbox.create_draft(user_id, raw)

    async def _finish(
        self,
        user_id: UUID,
        message_id: UUID,
        action: str,
        *,
        external_id: str | None,
        error: str | None,
    ) -> None:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await repo.get(message_id, lock=True)
            if m is None:
                return
            now = self.clock()
            if error is not None:
                m.status, m.last_error = MessageStatus.FAILED, error[:100]
            elif action == SEND:
                m.status, m.sent_at, m.external_id = MessageStatus.SENT, now, external_id
                m.last_error = None
            else:
                m.status, m.external_id, m.last_error = MessageStatus.GMAIL_DRAFT, external_id, None
            m.approval_id = None if action == CREATE_DRAFT or error else m.approval_id
            m.updated_at = now
            await repo.save(m)
            outcome = "failure" if error else "success"
            verb = "sent" if action == SEND else "gmail_draft_created"
            await self._audit(
                tx, m, f"outreach.{verb}", {"error": error} if error else {}, outcome=outcome
            )
            await self.events(tx).publish(user_id, EVENT, _payload(m))

    async def _release(self, user_id: UUID, approval_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            repo = self.repo(tx)
            m = await repo.for_approval(approval_id, lock=True)
            if m is None or m.status is not MessageStatus.AWAITING_APPROVAL:
                return
            m.status, m.approval_id, m.updated_at = MessageStatus.DRAFT, None, self.clock()
            await repo.save(m)
            await self._audit(tx, m, "outreach.approval_withdrawn", {})
            await self.events(tx).publish(user_id, EVENT, _payload(m))

    async def _email_payload(
        self, user_id: UUID, m: Message, ctx: OutreachContext, action: str
    ) -> dict[str, Any]:
        account = await self.mailbox.account_email(user_id)  # MAIL_NOT_CONNECTED if none
        attachments = [
            {
                "filename": name,
                "kind": a.kind,
                "draft_id": str(a.draft_id),
                "version_id": str(a.version_id),
                "sha256": a.sha256,
            }
            for name, a in self._attachment_names(m, ctx)
        ]
        return {
            "action": action,
            "outreach_id": str(m.id),
            "from": account,
            "to": m.recipient_email,
            "to_name": m.recipient_name,
            "subject": m.subject,
            "body": m.body,
            "attachments": attachments,
        }

    @staticmethod
    def _preview(payload: dict[str, Any], action: str) -> dict[str, Any]:
        verb = "Send this email" if action == SEND else "Create this draft in your Gmail"
        return {
            "kind": "email",
            "summary": f"{verb} to {payload['to']}",
            "from": payload["from"],
            "to": payload["to"],
            "subject": payload["subject"],
            "body": payload["body"],
            "attachments": [a["filename"] for a in payload["attachments"]],
        }

    def _check(self, m: Message, ctx: OutreachContext) -> list[Issue]:
        return check(m, Known(texts=ctx.known_texts(), has_documents=bool(ctx.attachments)))

    def _require_no_errors(self, m: Message, ctx: OutreachContext) -> None:
        if has_errors(self._check(m, ctx)):
            raise ValidationFailedError(
                "Fix the errors shown on the message first", code="MESSAGE_HAS_ERRORS"
            )

    @staticmethod
    def _attachment_names(m: Message, ctx: OutreachContext) -> list[tuple[str, Attachment]]:
        if not (m.channel.is_email and m.attach_documents):
            return []
        return [
            (attachment_filename(a.kind, m.language, ctx.sender.full_name), a)
            for a in ctx.attachments
        ]

    @staticmethod
    def _source(email: str | None, ctx: OutreachContext) -> RecipientSource | None:
        """The server decides where an address came from; the client cannot claim it."""
        if not email:
            return None
        found = {a.lower() for a in posting_addresses(ctx.posting_text, ctx.apply_url)}
        return RecipientSource.POSTING if email.lower() in found else RecipientSource.USER

    async def _get(self, user_id: UUID, message_id: UUID) -> Message:
        async with self.tx(user_id) as tx:
            return await self._load(self.repo(tx), message_id)

    @staticmethod
    async def _load(repo: OutreachRepository, message_id: UUID, *, lock: bool = False) -> Message:
        m = await repo.get(message_id, lock=lock)
        if m is None:
            raise NotFoundError("Message not found")
        return m

    async def _audit(
        self,
        tx: Tx,
        m: Message,
        action: str,
        data: dict[str, Any],
        *,
        outcome: str = "success",
    ) -> None:
        await self.audit(tx).append(
            AuditEntry(
                actor="user" if action != "outreach.sent" else "agent:outreach",
                action=action,
                outcome=outcome,
                user_id=m.user_id,
                target_type="outreach_message",
                target_id=str(m.id),
                data=data,
            )
        )


_DENY_TEXT = {
    "INTEGRATION_REQUIRED": "Connect Gmail first",
    "POLICY_DENY": "Your permissions do not allow this. Change it in Permissions.",
    "CAP_EXCEEDED": f"You reached the limit of {DAILY_SEND_CAP} emails a day",
    "NOT_IMPLEMENTED": "This action is not available",
}
