"""What outreach needs from the rest of the system, wired in the composition root."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from careerpilot.outreach.domain.context import Attachment, OutreachContext
from careerpilot.outreach.domain.messages import Message


class OutreachRepository(Protocol):
    async def add(self, message: Message) -> None: ...
    async def get(self, message_id: UUID, *, lock: bool = False) -> Message | None: ...
    async def for_approval(self, approval_id: UUID, *, lock: bool = False) -> Message | None: ...
    async def list_messages(self, application_id: UUID | None, limit: int) -> list[Message]: ...
    async def save(self, message: Message) -> None: ...
    async def delete(self, message_id: UUID) -> bool: ...
    async def sends_since(self, since: datetime) -> int: ...


class Contexts(Protocol):
    async def context(self, user_id: UUID, application_id: UUID) -> OutreachContext:
        """Raise NotFoundError unless the application is yours."""
        ...


class Pdfs(Protocol):
    async def read(self, user_id: UUID, attachment: Attachment) -> bytes:
        """The PDF bytes, refused unless they still match the attachment's SHA-256."""
        ...


class Mailbox(Protocol):
    @property
    def enabled(self) -> bool: ...
    async def is_connected(self, user_id: UUID) -> bool: ...
    async def account_email(self, user_id: UUID) -> str: ...
    async def create_draft(self, user_id: UUID, raw: bytes) -> str: ...
    async def send(self, user_id: UUID, raw: bytes) -> str: ...


@dataclass(frozen=True, slots=True)
class AuthOutcome:
    kind: str  # "allow", "require_approval" or "deny"
    reason: str | None
    approval_id: UUID | None


@dataclass(frozen=True, slots=True)
class ApprovalInfo:
    status: str  # pending, approved, rejected, expired, executing, executed, failed
    payload_sha256: str


Executor = Callable[[Mapping[str, Any]], Awaitable[dict[str, Any]]]


class Approvals(Protocol):
    async def authorize(
        self,
        user_id: UUID,
        action: str,
        payload: dict[str, Any],
        *,
        preview: dict[str, Any],
        gates_passed: bool,
    ) -> AuthOutcome: ...

    async def execute(
        self, user_id: UUID, approval_id: UUID, executor: Executor
    ) -> dict[str, Any]: ...

    async def info(self, user_id: UUID, approval_id: UUID) -> ApprovalInfo | None: ...
    async def reject(self, user_id: UUID, approval_id: UUID, payload_sha256: str) -> None: ...


class SendQueue(Protocol):
    async def execute(self, user_id: UUID, approval_id: UUID) -> None: ...


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...
