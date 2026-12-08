from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.extraction.domain.model import ACTIVE, ExtractionRun, ExtractionStatus, LlmCall
from careerpilot.extraction.infrastructure.models import (
    AiConsentRow,
    ExtractionRunRow,
    LlmCallRow,
)

_ACTIVE = [s.value for s in ACTIVE]


def _run(r: ExtractionRunRow) -> ExtractionRun:
    return ExtractionRun(
        id=r.id,
        user_id=r.user_id,
        document_id=r.document_id,
        version_id=r.version_id,
        status=ExtractionStatus(r.status),
        created_at=r.created_at,
        proposed_count=r.proposed_count,
        dropped_count=r.dropped_count,
        error=r.error,
        llm_call_id=r.llm_call_id,
        finished_at=r.finished_at,
    )


class SqlExtractionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def consent(self, user_id: UUID) -> tuple[datetime, str] | None:
        row = await self._s.get(AiConsentRow, user_id)
        return (row.granted_at, row.notice_version) if row else None

    async def grant_consent(self, user_id: UUID, at: datetime, notice_version: str) -> None:
        await self._s.execute(
            insert(AiConsentRow).values(
                user_id=user_id, granted_at=at, notice_version=notice_version
            )
        )

    async def withdraw_consent(self, user_id: UUID) -> bool:
        result = await self._s.execute(delete(AiConsentRow).where(AiConsentRow.user_id == user_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def spent_since(self, user_id: UUID, since: datetime) -> int:
        total = await self._s.scalar(
            select(func.coalesce(func.sum(LlmCallRow.cost_microusd), 0)).where(
                LlmCallRow.user_id == user_id, LlmCallRow.created_at >= since
            )
        )
        return int(total or 0)

    async def add_call(self, call: LlmCall) -> None:
        u = call.usage
        await self._s.execute(
            insert(LlmCallRow).values(
                id=call.id,
                user_id=call.user_id,
                purpose=call.purpose,
                model=u.model[:60],
                request_id=(u.request_id or None) and u.request_id[:100],
                input_tokens=u.input_tokens,
                output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_tokens,
                cache_write_tokens=u.cache_write_tokens,
                cost_microusd=u.cost_microusd(),
                outcome=call.outcome,
                created_at=call.created_at,
            )
        )

    async def add_run(self, run: ExtractionRun) -> bool:
        result = await self._s.execute(
            insert(ExtractionRunRow)
            .values(
                id=run.id,
                user_id=run.user_id,
                document_id=run.document_id,
                version_id=run.version_id,
                status=run.status.value,
                proposed_count=run.proposed_count,
                dropped_count=run.dropped_count,
                error=run.error,
                llm_call_id=run.llm_call_id,
                created_at=run.created_at,
                finished_at=run.finished_at,
            )
            .on_conflict_do_nothing(
                index_elements=["version_id"],
                index_where=text("status in ('queued', 'running')"),
            )
            .returning(ExtractionRunRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def get_run(self, run_id: UUID) -> ExtractionRun | None:
        row = await self._s.get(ExtractionRunRow, run_id)
        return _run(row) if row else None

    async def active_run(self, version_id: UUID) -> ExtractionRun | None:
        row = await self._s.scalar(
            select(ExtractionRunRow).where(
                ExtractionRunRow.version_id == version_id, ExtractionRunRow.status.in_(_ACTIVE)
            )
        )
        return _run(row) if row else None

    async def save_run(self, run: ExtractionRun) -> None:
        await self._s.execute(
            update(ExtractionRunRow)
            .where(ExtractionRunRow.id == run.id)
            .values(
                status=run.status.value,
                proposed_count=run.proposed_count,
                dropped_count=run.dropped_count,
                error=run.error,
                llm_call_id=run.llm_call_id,
                finished_at=run.finished_at,
            )
        )

    async def list_runs(self, document_id: UUID | None, limit: int) -> list[ExtractionRun]:
        query = select(ExtractionRunRow).order_by(ExtractionRunRow.created_at.desc()).limit(limit)
        if document_id is not None:
            query = query.where(ExtractionRunRow.document_id == document_id)
        return [_run(r) for r in (await self._s.scalars(query)).all()]
