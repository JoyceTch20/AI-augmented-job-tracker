from datetime import datetime
from uuid import UUID

from sqlalchemy import Text, cast, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.jobs.application.records import (
    DiscoveryRunRecord,
    PostingQuery,
    PostingSort,
    RunState,
    RunTrigger,
)
from careerpilot.jobs.domain.postings import (
    Board,
    Decision,
    Posting,
    PostingStatus,
    RemoteMode,
    Sighting,
    SourceKind,
    norm_company,
)
from careerpilot.jobs.infrastructure.models import (
    DiscoveryRunRow,
    JobBoardRow,
    JobPostingRow,
    JobSightingRow,
)
from careerpilot.shared.infrastructure.db import Database


def _board(r: JobBoardRow) -> Board:
    return Board(
        r.id,
        r.user_id,
        SourceKind(r.kind),
        r.token,
        r.name,
        r.enabled,
        r.created_at,
        r.last_run_at,
        r.last_error,
        r.last_count,
    )


def _sighting(r: JobSightingRow) -> Sighting:
    return Sighting(
        r.id,
        r.posting_id,
        SourceKind(r.source),
        r.external_id,
        r.collected_at,
        r.source_url,
        r.source_ref,
    )


def _posting(r: JobPostingRow, sightings: list[Sighting] | None = None) -> Posting:
    return Posting(
        id=r.id,
        user_id=r.user_id,
        title=r.title,
        company=r.company,
        description=r.description,
        fingerprint=r.fingerprint,
        simhash=r.simhash,
        first_seen_at=r.first_seen_at,
        last_seen_at=r.last_seen_at,
        location=r.location,
        remote=RemoteMode(r.remote),
        employment_type=r.employment_type,
        apply_url=r.apply_url,
        posted_at=r.posted_at,
        status=PostingStatus(r.status),
        decision=Decision(r.decision),
        starred=r.starred,
        discovered_via=SourceKind(r.discovered_via),
        sources=sightings or [],
        match_score=r.match_score,
        match_confidence=r.match_confidence,
    )


def _run(r: DiscoveryRunRow) -> DiscoveryRunRecord:
    return DiscoveryRunRecord(
        id=r.id,
        user_id=r.user_id,
        trigger=RunTrigger(r.trigger),
        status=RunState(r.status),
        created_at=r.created_at,
        boards=r.boards,
        fetched=r.fetched,
        new=r.new,
        updated=r.updated,
        filtered_out=r.filtered_out,
        closed=r.closed,
        errors=list(r.errors),
        finished_at=r.finished_at,
    )


def _posting_values(p: Posting) -> dict[str, object]:
    return {
        "title": p.title,
        "company": p.company,
        "company_norm": norm_company(p.company)[:200],
        "description": p.description,
        "fingerprint": p.fingerprint,
        "simhash": p.simhash,
        "location": p.location[:300] if p.location else None,
        "remote": p.remote.value,
        "employment_type": p.employment_type[:100] if p.employment_type else None,
        "apply_url": p.apply_url[:2000] if p.apply_url else None,
        "posted_at": p.posted_at,
        "status": p.status.value,
        "decision": p.decision.value,
        "starred": p.starred,
        "last_seen_at": p.last_seen_at,
    }


class SqlJobRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._s = session

    # --- boards ---------------------------------------------------------------------------

    async def add_board(self, board: Board) -> bool:
        result = await self._s.execute(
            insert(JobBoardRow)
            .values(
                id=board.id,
                user_id=board.user_id,
                kind=board.kind.value,
                token=board.token,
                name=board.name,
                enabled=board.enabled,
                created_at=board.created_at,
            )
            .on_conflict_do_nothing()
            .returning(JobBoardRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def get_board(self, board_id: UUID) -> Board | None:
        row = await self._s.get(JobBoardRow, board_id)
        return _board(row) if row else None

    async def list_boards(self) -> list[Board]:
        rows = await self._s.scalars(select(JobBoardRow).order_by(JobBoardRow.created_at))
        return [_board(r) for r in rows.all()]

    async def save_board(self, board: Board) -> None:
        await self._s.execute(
            update(JobBoardRow)
            .where(JobBoardRow.id == board.id)
            .values(
                name=board.name,
                enabled=board.enabled,
                last_run_at=board.last_run_at,
                last_error=board.last_error,
                last_count=board.last_count,
            )
        )

    async def delete_board(self, board_id: UUID) -> bool:
        result = await self._s.execute(delete(JobBoardRow).where(JobBoardRow.id == board_id))
        return bool(result.rowcount)  # type: ignore[attr-defined]

    # --- postings ---------------------------------------------------------------------------

    async def find_by_sighting(self, source: SourceKind, external_id: str) -> Posting | None:
        row = await self._s.scalar(
            select(JobPostingRow)
            .join(JobSightingRow, JobSightingRow.posting_id == JobPostingRow.id)
            .where(JobSightingRow.source == source.value, JobSightingRow.external_id == external_id)
        )
        return _posting(row) if row else None

    async def find_by_fingerprint(self, fingerprint: str) -> Posting | None:
        row = await self._s.scalar(
            select(JobPostingRow).where(JobPostingRow.fingerprint == fingerprint)
        )
        return _posting(row) if row else None

    async def candidates_for_near_duplicate(self, company_norm: str) -> list[Posting]:
        rows = await self._s.scalars(
            select(JobPostingRow).where(JobPostingRow.company_norm == company_norm[:200]).limit(500)
        )
        return [_posting(r) for r in rows.all()]

    async def add_posting(self, posting: Posting) -> None:
        await self._s.execute(
            insert(JobPostingRow).values(
                id=posting.id,
                user_id=posting.user_id,
                discovered_via=posting.discovered_via.value,
                first_seen_at=posting.first_seen_at,
                **_posting_values(posting),
            )
        )

    async def update_posting(self, posting: Posting) -> None:
        values = _posting_values(posting)
        del values["fingerprint"]  # identity is fixed at creation
        await self._s.execute(
            update(JobPostingRow).where(JobPostingRow.id == posting.id).values(**values)
        )

    async def add_sighting(self, user_id: UUID, sighting: Sighting) -> bool:
        result = await self._s.execute(
            insert(JobSightingRow)
            .values(
                id=sighting.id,
                user_id=user_id,
                posting_id=sighting.posting_id,
                source=sighting.source.value,
                external_id=sighting.external_id,
                source_url=sighting.source_url[:2000] if sighting.source_url else None,
                source_ref=sighting.source_ref,
                collected_at=sighting.collected_at,
                last_seen_at=sighting.collected_at,
            )
            .on_conflict_do_nothing()
            .returning(JobSightingRow.id)
        )
        return result.scalar_one_or_none() is not None

    async def touch_sighting(self, source: SourceKind, external_id: str, at: datetime) -> None:
        await self._s.execute(
            update(JobSightingRow)
            .where(JobSightingRow.source == source.value, JobSightingRow.external_id == external_id)
            .values(last_seen_at=at)
        )

    async def get_posting(self, posting_id: UUID) -> Posting | None:
        row = await self._s.get(JobPostingRow, posting_id)
        if row is None:
            return None
        sightings = await self._s.scalars(
            select(JobSightingRow)
            .where(JobSightingRow.posting_id == posting_id)
            .order_by(JobSightingRow.collected_at)
        )
        return _posting(row, [_sighting(s) for s in sightings.all()])

    async def set_match_summaries(
        self, summaries: list[tuple[UUID, int | None, float | None]]
    ) -> None:
        for posting_id, score, confidence in summaries:
            await self._s.execute(
                update(JobPostingRow)
                .where(JobPostingRow.id == posting_id)
                .values(match_score=score, match_confidence=confidence)
            )

    async def open_postings(self, limit: int) -> list[Posting]:
        rows = await self._s.scalars(
            select(JobPostingRow)
            .where(JobPostingRow.status == PostingStatus.OPEN.value)
            .order_by(JobPostingRow.last_seen_at.desc())
            .limit(limit)
        )
        return [_posting(r) for r in rows.all()]

    async def list_postings(self, query: PostingQuery) -> list[Posting]:
        stmt = select(JobPostingRow)
        if query.decision is not None:
            stmt = stmt.where(JobPostingRow.decision == query.decision.value)
        if query.starred is not None:
            stmt = stmt.where(JobPostingRow.starred == query.starred)
        if query.remote is not None:
            stmt = stmt.where(JobPostingRow.remote == query.remote.value)
        if not query.include_closed:
            stmt = stmt.where(JobPostingRow.status == PostingStatus.OPEN.value)
        if query.source is not None:
            stmt = stmt.where(
                select(JobSightingRow.id)
                .where(
                    JobSightingRow.posting_id == JobPostingRow.id,
                    JobSightingRow.source == query.source.value,
                )
                .exists()
            )
        if query.q:
            pattern = (
                "%" + query.q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            )
            stmt = stmt.where(
                or_(
                    JobPostingRow.title.ilike(pattern, escape="\\"),
                    JobPostingRow.company.ilike(pattern, escape="\\"),
                    cast(JobPostingRow.location, Text).ilike(pattern, escape="\\"),
                )
            )
        order = (
            (JobPostingRow.match_score.desc().nulls_last(), JobPostingRow.first_seen_at.desc())
            if query.sort is PostingSort.SCORE
            else (JobPostingRow.starred.desc(), JobPostingRow.first_seen_at.desc())
        )
        stmt = stmt.order_by(*order, JobPostingRow.id).limit(query.limit).offset(query.offset)
        rows = (await self._s.scalars(stmt)).all()
        if not rows:
            return []
        sightings = await self._s.scalars(
            select(JobSightingRow).where(JobSightingRow.posting_id.in_([r.id for r in rows]))
        )
        by_posting: dict[UUID, list[Sighting]] = {}
        for s in sightings.all():
            by_posting.setdefault(s.posting_id, []).append(_sighting(s))
        return [_posting(r, by_posting.get(r.id, [])) for r in rows]

    async def open_board_postings(self, kind: SourceKind, token: str) -> list[tuple[UUID, str]]:
        rows = await self._s.execute(
            select(JobSightingRow.posting_id, JobSightingRow.external_id)
            .join(JobPostingRow, JobPostingRow.id == JobSightingRow.posting_id)
            .where(
                JobSightingRow.source == kind.value,
                func.lower(JobSightingRow.source_ref) == token.lower(),
                JobPostingRow.status == PostingStatus.OPEN.value,
            )
        )
        return [(r[0], r[1]) for r in rows.all()]

    async def close_postings(self, ids: list[UUID]) -> None:
        if ids:
            await self._s.execute(
                update(JobPostingRow)
                .where(JobPostingRow.id.in_(ids))
                .values(status=PostingStatus.CLOSED.value)
            )

    # --- runs ---------------------------------------------------------------------------------

    async def add_run(self, run: DiscoveryRunRecord) -> None:
        await self._s.execute(insert(DiscoveryRunRow).values(**_run_values(run)))

    async def save_run(self, run: DiscoveryRunRecord) -> None:
        values = _run_values(run)
        for key in ("id", "user_id", "trigger", "created_at"):
            del values[key]
        await self._s.execute(
            update(DiscoveryRunRow).where(DiscoveryRunRow.id == run.id).values(**values)
        )

    async def list_runs(self, limit: int) -> list[DiscoveryRunRecord]:
        rows = await self._s.scalars(
            select(DiscoveryRunRow).order_by(DiscoveryRunRow.created_at.desc()).limit(limit)
        )
        return [_run(r) for r in rows.all()]

    async def last_run_started(self) -> datetime | None:
        return await self._s.scalar(select(func.max(DiscoveryRunRow.created_at)))


def _run_values(run: DiscoveryRunRecord) -> dict[str, object]:
    return {
        "id": run.id,
        "user_id": run.user_id,
        "trigger": run.trigger.value,
        "status": run.status.value,
        "boards": run.boards,
        "fetched": run.fetched,
        "new": run.new,
        "updated": run.updated,
        "filtered_out": run.filtered_out,
        "closed": run.closed,
        "errors": run.errors,
        "created_at": run.created_at,
        "finished_at": run.finished_at,
    }


class SqlDueUsers:
    """Cross-tenant, through the narrow `due_discovery_users` function (user ids only)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def due_for_discovery(self, older_than: datetime, limit: int) -> list[UUID]:
        async with self._db.transaction() as tx:
            rows = await tx.session.execute(
                text("select due_discovery_users(:older, :limit)"),
                {"older": older_than, "limit": limit},
            )
            return [r[0] for r in rows.all()]
