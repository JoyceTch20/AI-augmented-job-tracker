"""SQLAlchemy implementations of governance ports. RLS restricts every query to the tenant."""

from datetime import datetime
from typing import Any, cast
from uuid import UUID

import structlog
from sqlalchemy import func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.governance.application.ports import AuditEntry, AuditRecord
from careerpilot.governance.application.services import GovernanceRepos
from careerpilot.governance.domain.actions import PolicyMode
from careerpilot.governance.domain.approvals import Approval, ApprovalStatus
from careerpilot.governance.infrastructure.models import (
    ApprovalRequestRow,
    AuditLogRow,
    PermissionPolicyRow,
)
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.hashing import canonical_json
from careerpilot.shared.ids import uuid7
from careerpilot.shared.infrastructure.db import SqlTx


def _session(tx: Tx) -> AsyncSession:
    return cast(SqlTx, tx).session


class SqlPolicyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get_modes(self) -> dict[str, PolicyMode]:
        rows = await self._s.execute(select(PermissionPolicyRow.action, PermissionPolicyRow.mode))
        return {action: PolicyMode(mode) for action, mode in rows.all()}

    async def upsert(self, user_id: UUID, action: str, mode: PolicyMode) -> None:
        stmt = pg_insert(PermissionPolicyRow).values(
            id=uuid7(),
            user_id=user_id,
            action=action,
            mode=mode.value,
            constraints={},
            created_at=func.now(),
            updated_at=func.now(),
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["user_id", "action"],
            set_={"mode": mode.value, "updated_at": func.now()},
        )
        await self._s.execute(stmt)


def _to_approval(row: ApprovalRequestRow) -> Approval:
    return Approval(
        id=row.id,
        user_id=row.user_id,
        action=row.action,
        payload=row.payload,
        payload_sha256=row.payload_sha256,
        preview=row.preview,
        status=ApprovalStatus(row.status),
        created_at=row.created_at,
        expires_at=row.expires_at,
        run_id=row.run_id,
        decided_at=row.decided_at,
        executed_at=row.executed_at,
        decision_note=row.decision_note,
        result=row.result,
    )


class SqlApprovalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, a: Approval) -> None:
        await self._s.execute(
            insert(ApprovalRequestRow).values(
                id=a.id,
                user_id=a.user_id,
                run_id=a.run_id,
                action=a.action,
                payload=a.payload,
                payload_sha256=a.payload_sha256,
                preview=a.preview,
                status=a.status.value,
                created_at=a.created_at,
                expires_at=a.expires_at,
            )
        )

    async def get(self, approval_id: UUID) -> Approval | None:
        row = await self._s.get(ApprovalRequestRow, approval_id)
        return _to_approval(row) if row else None

    async def list(self, status: ApprovalStatus | None, limit: int) -> list[Approval]:
        q = select(ApprovalRequestRow).order_by(ApprovalRequestRow.created_at.desc()).limit(limit)
        if status is not None:
            q = q.where(ApprovalRequestRow.status == status.value)
        return [_to_approval(r) for r in (await self._s.scalars(q)).all()]

    async def record_decision(
        self, approval_id: UUID, status: ApprovalStatus, decided_at: datetime, note: str | None
    ) -> None:
        await self._s.execute(
            update(ApprovalRequestRow)
            .where(ApprovalRequestRow.id == approval_id)
            .values(status=status.value, decided_at=decided_at, decision_note=note)
        )

    async def claim_for_execution(self, approval_id: UUID, now: datetime) -> Approval | None:
        row = (
            await self._s.scalars(
                update(ApprovalRequestRow)
                .where(
                    ApprovalRequestRow.id == approval_id,
                    ApprovalRequestRow.status == ApprovalStatus.APPROVED.value,
                    ApprovalRequestRow.expires_at > now,
                )
                .values(status=ApprovalStatus.EXECUTING.value)
                .returning(ApprovalRequestRow)
                .execution_options(synchronize_session=False)
            )
        ).one_or_none()
        return _to_approval(row) if row else None

    async def finish_execution(
        self, approval_id: UUID, status: ApprovalStatus, at: datetime, result: dict[str, Any]
    ) -> None:
        await self._s.execute(
            update(ApprovalRequestRow)
            .where(ApprovalRequestRow.id == approval_id)
            .values(status=status.value, executed_at=at, result=result)
        )


class SqlAuditLog:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def append(self, e: AuditEntry) -> int:
        request_id = structlog.contextvars.get_contextvars().get("request_id")
        result = await self._s.execute(
            text(
                "select append_audit(:user_id, :actor, :action, :target_type, :target_id, "
                ":outcome, :approval_request_id, :request_id, cast(:data as jsonb))"
            ),
            {
                "user_id": e.user_id,
                "actor": e.actor,
                "action": e.action,
                "target_type": e.target_type,
                "target_id": e.target_id,
                "outcome": e.outcome,
                "approval_request_id": e.approval_request_id,
                "request_id": request_id,
                "data": canonical_json(e.data),
            },
        )
        return int(result.scalar_one())

    async def list_recent(self, limit: int) -> list[AuditRecord]:
        rows = await self._s.scalars(
            select(AuditLogRow).order_by(AuditLogRow.id.desc()).limit(limit)
        )
        return [
            AuditRecord(
                id=r.id,
                created_at=r.created_at,
                actor=r.actor,
                action=r.action,
                outcome=r.outcome,
                target_type=r.target_type,
                target_id=r.target_id,
                approval_request_id=r.approval_request_id,
                data=r.data,
            )
            for r in rows.all()
        ]


class NoIntegrations:
    """Phase 0: no integrations exist yet, so any action requiring one is denied."""

    async def is_connected(self, user_id: UUID, provider: str) -> bool:
        return False


class NoCaps:
    """Phase 0: usage caps arrive with the first capped action."""

    async def within_caps(self, user_id: UUID, action: str) -> bool:
        return True


SQL_GOVERNANCE_REPOS = GovernanceRepos(
    policies=lambda tx: SqlPolicyRepository(_session(tx)),
    approvals=lambda tx: SqlApprovalRepository(_session(tx)),
    audit=lambda tx: SqlAuditLog(_session(tx)),
)
