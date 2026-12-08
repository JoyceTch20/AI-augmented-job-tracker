"""SQL adapters for the knowledge ports. Row-level security scopes every query to the user."""

from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.knowledge.application.services import KnowledgeRepos
from careerpilot.knowledge.domain.facts import Fact, FactKind, Origin, Provenance, parse_fields
from careerpilot.knowledge.domain.revisions import Entity, Operation, Revision
from careerpilot.knowledge.domain.suggestions import Suggestion, SuggestionStatus
from careerpilot.knowledge.infrastructure.models import (
    FactRevisionRow,
    FactRow,
    FactSuggestionRow,
    PreferencesRow,
    ProfileRow,
)
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.clock import utcnow
from careerpilot.shared.errors import ConflictError
from careerpilot.shared.infrastructure.db import SqlTx

DUPLICATE_INDEXES = {
    "uq_facts_skill_name": "You already have this skill",
    "uq_facts_language": "You already have this language",
}


def _decimal(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 3)))


def _float(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _origin_values(o: Origin) -> dict[str, Any]:
    return {
        "provenance": o.provenance.value,
        "source_document_id": o.source_document_id,
        "source_span": o.source_span,
        "confidence": _decimal(o.confidence),
    }


def _to_fact(r: FactRow) -> Fact:
    kind = FactKind(r.kind)
    return Fact(
        id=r.id,
        user_id=r.user_id,
        kind=kind,
        fields=parse_fields(kind, r.data),
        origin=Origin(
            provenance=Provenance(r.provenance),
            source_document_id=r.source_document_id,
            source_span=r.source_span,
            confidence=_float(r.confidence),
            validated_at=r.validated_at,
        ),
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def _duplicate(exc: IntegrityError) -> ConflictError | None:
    message = str(exc.orig)
    for index, text in DUPLICATE_INDEXES.items():
        if index in message:
            return ConflictError(text, code="FACT_DUPLICATE")
    return None


class SqlFactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def get(self, fact_id: UUID) -> Fact | None:
        # populate_existing: writes here use Core statements, so never trust the ORM cache.
        row = await self._s.scalar(
            select(FactRow).where(FactRow.id == fact_id).execution_options(populate_existing=True)
        )
        return _to_fact(row) if row else None

    async def list_facts(self, kind: FactKind | None) -> list[Fact]:
        query = (
            select(FactRow)
            .order_by(FactRow.kind, FactRow.created_at)
            .execution_options(populate_existing=True)
        )
        if kind is not None:
            query = query.where(FactRow.kind == kind.value)
        return [_to_fact(r) for r in (await self._s.scalars(query)).all()]

    async def children(self, parent_id: UUID) -> list[Fact]:
        rows = await self._s.scalars(
            select(FactRow)
            .where(FactRow.parent_id == parent_id)
            .execution_options(populate_existing=True)
        )
        return [_to_fact(r) for r in rows.all()]

    async def add(self, f: Fact) -> None:
        values = {
            "id": f.id,
            "user_id": f.user_id,
            "kind": f.kind.value,
            "parent_id": f.fields.parent_id(),
            "data": f.fields.model_dump(mode="json"),
            "validated_at": f.origin.validated_at,
            "created_at": f.created_at,
            "updated_at": f.updated_at,
            **_origin_values(f.origin),
        }
        await self._write(insert(FactRow).values(**values))

    async def update(self, f: Fact) -> None:
        values = {
            "parent_id": f.fields.parent_id(),
            "data": f.fields.model_dump(mode="json"),
            "validated_at": f.origin.validated_at,
            "updated_at": f.updated_at,
            **_origin_values(f.origin),
        }
        await self._write(update(FactRow).where(FactRow.id == f.id).values(**values))

    async def delete(self, fact_id: UUID) -> None:
        await self._s.execute(delete(FactRow).where(FactRow.id == fact_id))

    async def _write(self, statement: Any) -> None:
        try:
            async with self._s.begin_nested():  # a duplicate must not poison the transaction
                await self._s.execute(statement)
        except IntegrityError as exc:
            conflict = _duplicate(exc)
            if conflict is None:
                raise
            raise conflict from exc


class SqlDocumentStore:
    def __init__(self, session: AsyncSession, row: type[ProfileRow] | type[PreferencesRow]) -> None:
        self._s = session
        self._row = row

    async def get(self, user_id: UUID) -> dict[str, Any] | None:
        row = cast(
            ProfileRow | PreferencesRow | None,
            await self._s.scalar(
                select(self._row)
                .where(self._row.user_id == user_id)
                .execution_options(populate_existing=True)
            ),
        )
        return dict(row.data) if row else None

    async def put(self, user_id: UUID, data: dict[str, Any]) -> None:
        now = utcnow()
        statement = pg_insert(self._row).values(user_id=user_id, data=data, updated_at=now)
        await self._s.execute(
            statement.on_conflict_do_update(
                index_elements=[self._row.user_id], set_={"data": data, "updated_at": now}
            )
        )


class SqlRevisionLog:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def append(self, user_id: UUID, r: Revision) -> None:
        await self._s.execute(
            insert(FactRevisionRow).values(
                user_id=user_id,
                entity=r.entity.value,
                entity_id=r.entity_id,
                op=r.op.value,
                before=r.before,
                after=r.after,
                actor=r.actor,
                reason=r.reason,
                created_at=utcnow(),
            )
        )

    async def for_entity(self, entity: Entity, entity_id: UUID, limit: int) -> list[Revision]:
        rows = await self._s.scalars(
            select(FactRevisionRow)
            .where(FactRevisionRow.entity == entity.value, FactRevisionRow.entity_id == entity_id)
            .order_by(FactRevisionRow.id.desc())
            .limit(limit)
        )
        return [
            Revision(
                entity=Entity(r.entity),
                entity_id=r.entity_id,
                op=Operation(r.op),
                before=r.before,
                after=r.after,
                actor=r.actor,
                reason=r.reason,
                id=r.id,
                created_at=r.created_at,
            )
            for r in rows.all()
        ]


def _to_suggestion(r: FactSuggestionRow) -> Suggestion:
    return Suggestion(
        id=r.id,
        user_id=r.user_id,
        kind=FactKind(r.kind),
        target_id=r.target_id,
        proposed=dict(r.proposed),
        reason=r.reason,
        origin=Origin(
            provenance=Provenance(r.provenance),
            source_document_id=r.source_document_id,
            source_span=r.source_span,
            confidence=_float(r.confidence),
        ),
        created_by=r.created_by,
        status=SuggestionStatus(r.status),
        created_at=r.created_at,
        decided_at=r.decided_at,
        fact_id=r.fact_id,
        parent_suggestion_id=r.parent_suggestion_id,
    )


class SqlSuggestionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    async def add(self, s: Suggestion) -> None:
        await self._s.execute(
            insert(FactSuggestionRow).values(
                id=s.id,
                user_id=s.user_id,
                kind=s.kind.value,
                target_id=s.target_id,
                proposed=s.proposed,
                reason=s.reason,
                created_by=s.created_by,
                status=s.status.value,
                created_at=s.created_at,
                parent_suggestion_id=s.parent_suggestion_id,
                **_origin_values(s.origin),
            )
        )

    async def get(self, suggestion_id: UUID) -> Suggestion | None:
        row = await self._s.scalar(
            select(FactSuggestionRow)
            .where(FactSuggestionRow.id == suggestion_id)
            .execution_options(populate_existing=True)
        )
        return _to_suggestion(row) if row else None

    async def list_suggestions(self, status: SuggestionStatus | None) -> list[Suggestion]:
        query = select(FactSuggestionRow).order_by(FactSuggestionRow.created_at)
        if status is not None:
            query = query.where(FactSuggestionRow.status == status.value)
        return [_to_suggestion(r) for r in (await self._s.scalars(query)).all()]

    async def save_decision(self, s: Suggestion) -> bool:
        decided = await self._s.scalars(
            update(FactSuggestionRow)
            .where(
                FactSuggestionRow.id == s.id,
                FactSuggestionRow.status == SuggestionStatus.PENDING.value,
            )
            .values(status=s.status.value, decided_at=s.decided_at, fact_id=s.fact_id)
            .returning(FactSuggestionRow.id)
        )
        return decided.first() is not None


def _session(tx: Tx) -> AsyncSession:
    return cast(SqlTx, tx).session


SQL_KNOWLEDGE_REPOS = KnowledgeRepos(
    facts=lambda tx: SqlFactRepository(_session(tx)),
    profiles=lambda tx: SqlDocumentStore(_session(tx), ProfileRow),
    preferences=lambda tx: SqlDocumentStore(_session(tx), PreferencesRow),
    revisions=lambda tx: SqlRevisionLog(_session(tx)),
    suggestions=lambda tx: SqlSuggestionRepository(_session(tx)),
)
