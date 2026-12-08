"""Job discovery use cases: followed boards, discovery runs, URL and text imports, the feed.

Reading a source never acts on it: nothing is applied to or sent from here. Every posting keeps
where and when it was seen (sightings), and the same job seen twice is stored once.
"""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit
from uuid import UUID

import structlog

from careerpilot.governance.application.ports import AuditEntry, AuditLog
from careerpilot.jobs.application.ports import (
    BoardReader,
    DueUsers,
    JobQueue,
    JobRepository,
    PageReader,
    SourceError,
)
from careerpilot.jobs.application.records import (
    DiscoveryRunRecord,
    PostingQuery,
    RunState,
    RunTrigger,
)
from careerpilot.jobs.domain.postings import (
    BOARD_KINDS,
    BOARD_TOKEN,
    Board,
    Decision,
    Posting,
    PostingStatus,
    RawPosting,
    Sighting,
    SourceKind,
    fingerprint,
    is_near_duplicate,
    norm_company,
    remote_mode,
    simhash,
    title_matches,
)
from careerpilot.jobs.domain.text import tidy
from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import (
    ConflictError,
    NotFoundError,
    TooManyRequestsError,
    ValidationFailedError,
)
from careerpilot.shared.ids import uuid7

DISCOVER_TASK = "jobs:discover"
MAX_BOARDS = 50
MANUAL_COOLDOWN = timedelta(minutes=10)
DAILY = timedelta(hours=23)

log = structlog.get_logger(__name__)

Outcome = Literal["new", "updated", "seen"]


@dataclass(frozen=True, slots=True)
class JobRepos:
    jobs: Callable[[Tx], JobRepository]
    events: Callable[[Tx], "EventPublisher"]
    audit: Callable[[Tx], AuditLog]


class EventPublisher(Protocol):
    async def publish(self, user_id: UUID, type_: str, payload: dict[str, Any]) -> int: ...


@dataclass(frozen=True, slots=True)
class Imported:
    posting: Posting
    created: bool


def _source_failure(exc: SourceError) -> Exception:
    if exc.code in ("SOURCE_NOT_FOUND",):
        return NotFoundError(exc.message, code=exc.code)
    if exc.code in ("SOURCE_UNAVAILABLE",):
        return ConflictError(exc.message, code=exc.code)
    return ValidationFailedError(exc.message, code=exc.code)


@dataclass(slots=True)
class JobsService:
    tx: TxFactory
    repos: JobRepos
    boards: BoardReader
    pages: PageReader
    knowledge: KnowledgeService
    queue: JobQueue
    due: DueUsers
    clock: Clock = utcnow
    # Called after postings were added or changed (wired to matching by the composition root;
    # jobs does not depend on matching). Failures are logged, never raised to the caller.
    on_postings_changed: Callable[[UUID], Awaitable[None]] | None = None

    # --- followed boards ---------------------------------------------------------------

    async def list_boards(self, user_id: UUID) -> list[Board]:
        async with self.tx(user_id) as tx:
            return await self.repos.jobs(tx).list_boards()

    async def follow_board(self, user_id: UUID, kind: SourceKind, token: str) -> Board:
        token = token.strip()
        if kind not in BOARD_KINDS:
            raise ValidationFailedError("Choose Greenhouse, Lever or Ashby", code="SOURCE_KIND")
        if not BOARD_TOKEN.fullmatch(token):
            raise ValidationFailedError(
                "Enter the board name as it appears in the board's address", code="BOARD_TOKEN"
            )
        async with self.tx(user_id) as tx:
            followed = await self.repos.jobs(tx).list_boards()
        if any(b.kind is kind and b.token.lower() == token.lower() for b in followed):
            raise ConflictError("You already follow this board", code="BOARD_EXISTS")
        if len(followed) >= MAX_BOARDS:
            raise ValidationFailedError(
                f"You can follow up to {MAX_BOARDS} boards", code="TOO_MANY_BOARDS"
            )
        try:  # checks the board exists, outside any transaction
            name = await self.boards.board_name(kind, token)
        except SourceError as exc:
            raise _source_failure(exc) from exc
        board = Board(uuid7(), user_id, kind, token, name[:200], True, self.clock())
        async with self.tx(user_id) as tx:
            if not await self.repos.jobs(tx).add_board(board):
                raise ConflictError("You already follow this board", code="BOARD_EXISTS")
            await self._audit(tx, user_id, "jobs.board_followed", f"{kind}:{token}")
        return board

    async def set_board_enabled(self, user_id: UUID, board_id: UUID, enabled: bool) -> Board:
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            board = await repo.get_board(board_id)
            if board is None:
                raise NotFoundError("Board not found", code="BOARD_NOT_FOUND")
            board = replace(board, enabled=enabled)
            await repo.save_board(board)
            return board

    async def unfollow_board(self, user_id: UUID, board_id: UUID) -> None:
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            board = await repo.get_board(board_id)
            if board is None or not await repo.delete_board(board_id):
                raise NotFoundError("Board not found", code="BOARD_NOT_FOUND")
            await self._audit(tx, user_id, "jobs.board_unfollowed", f"{board.kind}:{board.token}")

    # --- discovery runs ----------------------------------------------------------------

    async def list_runs(self, user_id: UUID, limit: int = 10) -> list[DiscoveryRunRecord]:
        async with self.tx(user_id) as tx:
            return await self.repos.jobs(tx).list_runs(limit)

    async def start_discovery(
        self, user_id: UUID, trigger: RunTrigger = RunTrigger.MANUAL
    ) -> DiscoveryRunRecord:
        now = self.clock()
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            boards = [b for b in await repo.list_boards() if b.enabled]
            if not boards:
                raise ValidationFailedError("Follow at least one job board first", code="NO_BOARDS")
            last = await repo.last_run_started()
            if trigger is RunTrigger.MANUAL and last and now - last < MANUAL_COOLDOWN:
                wait = int((MANUAL_COOLDOWN - (now - last)).total_seconds()) + 1
                raise TooManyRequestsError(
                    "A search ran a moment ago. Try again in a few minutes.",
                    code="DISCOVERY_COOLDOWN",
                    retry_after=wait,
                )
            run = DiscoveryRunRecord(
                uuid7(), user_id, trigger, RunState.RUNNING, now, boards=len(boards)
            )
            await repo.add_run(run)
            await self._event(tx, run)
        await self.queue.enqueue(DISCOVER_TASK, user_id=str(user_id), run_id=str(run.id))
        return run

    async def schedule_due(self, limit: int = 500) -> int:
        """Called hourly by the worker: start the daily discovery of users who are due."""
        users = await self.due.due_for_discovery(self.clock() - DAILY, limit)
        started = 0
        for user_id in users:
            try:
                await self.start_discovery(user_id, RunTrigger.SCHEDULED)
                started += 1
            except Exception:  # one user's problem must not stop the others
                log.exception("scheduled_discovery_failed")
        return started

    async def run_discovery(self, user_id: UUID, run_id: UUID) -> DiscoveryRunRecord | None:
        """Worker step: read every enabled board, store what matches, close what disappeared."""
        async with self.tx(user_id) as tx:
            runs = await self.repos.jobs(tx).list_runs(50)
            boards = [b for b in await self.repos.jobs(tx).list_boards() if b.enabled]
        run = next((r for r in runs if r.id == run_id), None)
        if run is None or run.status is not RunState.RUNNING or run.finished_at is not None:
            return run
        targets = list((await self.knowledge.get_preferences(user_id)).target_titles)
        totals = {"fetched": 0, "new": 0, "updated": 0, "filtered_out": 0, "closed": 0}
        errors: list[dict[str, Any]] = []
        for board in boards:
            try:
                raws = await self.boards.read_board(board.kind, board.token)
            except SourceError as exc:
                errors.append({"board": f"{board.kind}:{board.token}", "code": exc.code})
                async with self.tx(user_id) as tx:
                    await self.repos.jobs(tx).save_board(
                        replace(board, last_run_at=self.clock(), last_error=exc.code)
                    )
                continue
            raws = [
                replace(r, company=board.name if r.company == board.token else r.company)
                for r in raws
            ]
            counts = await self._ingest_board(user_id, board, raws, targets)
            for key, value in counts.items():
                totals[key] += value
        async with self.tx(user_id) as tx:
            done = replace(
                run,
                status=RunState.DONE
                if len(errors) < len(boards) or not boards
                else RunState.FAILED,
                errors=errors,
                finished_at=self.clock(),
                fetched=totals["fetched"],
                new=totals["new"],
                updated=totals["updated"],
                filtered_out=totals["filtered_out"],
                closed=totals["closed"],
            )
            await self.repos.jobs(tx).save_run(done)
            await self._event(tx, done)
        if done.new or done.updated:
            await self._changed(user_id)
        return done

    async def _ingest_board(
        self, user_id: UUID, board: Board, raws: list[RawPosting], targets: list[str]
    ) -> dict[str, int]:
        now = self.clock()
        counts = {"fetched": len(raws), "new": 0, "updated": 0, "filtered_out": 0, "closed": 0}
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            for raw in raws:
                if not title_matches(raw.title, targets):
                    counts["filtered_out"] += 1
                    continue
                outcome = await self._ingest(repo, user_id, raw, now, board.kind)
                if outcome != "seen":
                    counts[outcome] += 1
            # Jobs no longer on the board are closed (whatever the filter said about them).
            # A posting can be listed under several ids: it is gone only when none is listed.
            listed = {r.external_id for r in raws}
            seen: set[UUID] = set()
            still: set[UUID] = set()
            for pid, ext in await repo.open_board_postings(board.kind, board.token):
                seen.add(pid)
                if ext in listed:
                    still.add(pid)
            gone = sorted(seen - still)
            await repo.close_postings(gone)
            counts["closed"] = len(gone)
            await repo.save_board(
                replace(board, last_run_at=now, last_error=None, last_count=len(raws))
            )
        return counts

    async def _ingest(
        self,
        repo: JobRepository,
        user_id: UUID,
        raw: RawPosting,
        now: datetime,
        via: SourceKind,
    ) -> Outcome:
        description = tidy(raw.description)
        text_hash = simhash(f"{raw.title}\n{description}")
        existing = await repo.find_by_sighting(raw.source, raw.external_id)
        if existing is not None:
            await repo.touch_sighting(raw.source, raw.external_id, now)
            refreshed = replace(
                existing,
                title=raw.title[:300],
                description=description,
                location=raw.location,
                remote=raw.remote,
                employment_type=raw.employment_type,
                apply_url=raw.apply_url or existing.apply_url,
                simhash=text_hash,
                status=PostingStatus.OPEN,
                last_seen_at=now,
            )
            changed = (
                refreshed.title != existing.title
                or refreshed.description != existing.description
                or existing.status is PostingStatus.CLOSED
            )
            await repo.update_posting(refreshed)
            return "updated" if changed else "seen"

        fp = fingerprint(raw.company, raw.title, raw.location)
        same = await repo.find_by_fingerprint(fp)
        if same is None:
            same = next(
                (
                    p
                    for p in await repo.candidates_for_near_duplicate(norm_company(raw.company))
                    if is_near_duplicate(p, raw.company, raw.title, raw.location, text_hash)
                ),
                None,
            )
        sighting = Sighting(
            uuid7(),
            same.id if same else uuid7(),
            raw.source,
            raw.external_id[:500],
            now,
            raw.source_url,
            (raw.source_ref or "")[:200] or None,
        )
        if same is not None:  # the same job from another source: one posting, two sightings
            await repo.add_sighting(user_id, sighting)
            await repo.update_posting(replace(same, last_seen_at=now, status=PostingStatus.OPEN))
            return "updated"
        posting = Posting(
            id=sighting.posting_id,
            user_id=user_id,
            title=raw.title[:300],
            company=raw.company[:200],
            description=description,
            fingerprint=fp,
            simhash=text_hash,
            first_seen_at=now,
            last_seen_at=now,
            location=raw.location,
            remote=raw.remote,
            employment_type=raw.employment_type,
            apply_url=raw.apply_url,
            posted_at=raw.posted_at,
            discovered_via=via,
        )
        await repo.add_posting(posting)
        await repo.add_sighting(user_id, sighting)
        return "new"

    # --- one-off imports -----------------------------------------------------------------

    async def import_url(self, user_id: UUID, url: str) -> Imported:
        """Read one job page the user gave (on their request, once)."""
        try:
            raw = await self.pages.read_url(url)
        except SourceError as exc:
            async with self.tx(user_id) as tx:
                await self._audit(
                    tx, user_id, "jobs.url_import", _host(url), "failure", {"code": exc.code}
                )
            raise _source_failure(exc) from exc
        imported = await self._import(user_id, raw, SourceKind.URL)
        async with self.tx(user_id) as tx:
            await self._audit(
                tx,
                user_id,
                "jobs.url_import",
                _host(url),
                "success",
                {"posting_id": str(imported.posting.id)},
            )
        return imported

    async def import_text(
        self,
        user_id: UUID,
        *,
        title: str,
        company: str,
        text: str,
        location: str | None = None,
        url: str | None = None,
    ) -> Imported:
        """A job description the user pasted (the way in for sites we may not read)."""
        description = tidy(text)
        if len(description) < 50:
            raise ValidationFailedError(
                "Paste the whole job description (at least a few sentences)", code="TEXT_TOO_SHORT"
            )
        digest = hashlib.sha256(f"{company}|{title}|{description}".encode()).hexdigest()
        raw = RawPosting(
            source=SourceKind.PASTE,
            external_id=digest,
            title=title.strip()[:300],
            company=company.strip()[:200],
            description=description,
            source_url=url,
            apply_url=url,
            location=(location or "").strip() or None,
            # From what the user typed in the short fields only: descriptions say "remote" in
            # too many ways ("no remote work") to be trusted.
            remote=remote_mode(location, title),
        )
        return await self._import(user_id, raw, SourceKind.PASTE)

    async def _import(self, user_id: UUID, raw: RawPosting, via: SourceKind) -> Imported:
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            outcome = await self._ingest(repo, user_id, raw, self.clock(), via)
            posting = await repo.find_by_sighting(raw.source, raw.external_id)
        if posting is None:  # pragma: no cover - the ingest just stored it
            raise NotFoundError("Job not found", code="JOB_NOT_FOUND")
        await self._changed(user_id)
        return Imported(await self.get_posting(user_id, posting.id), outcome == "new")

    # --- the feed ------------------------------------------------------------------------

    async def open_postings(self, user_id: UUID, limit: int = 2000) -> list[Posting]:
        """Every open posting, newest first (for matching)."""
        async with self.tx(user_id) as tx:
            return await self.repos.jobs(tx).open_postings(limit)

    async def record_match_summaries(
        self, user_id: UUID, summaries: list[tuple[UUID, int | None, float | None]]
    ) -> None:
        async with self.tx(user_id) as tx:
            await self.repos.jobs(tx).set_match_summaries(summaries)

    async def list_postings(self, user_id: UUID, query: PostingQuery) -> list[Posting]:
        async with self.tx(user_id) as tx:
            return await self.repos.jobs(tx).list_postings(query)

    async def get_posting(self, user_id: UUID, posting_id: UUID) -> Posting:
        async with self.tx(user_id) as tx:
            posting = await self.repos.jobs(tx).get_posting(posting_id)
        if posting is None:
            raise NotFoundError("Job not found", code="JOB_NOT_FOUND")
        return posting

    async def decide(
        self,
        user_id: UUID,
        posting_id: UUID,
        *,
        decision: Decision | None = None,
        starred: bool | None = None,
    ) -> Posting:
        async with self.tx(user_id) as tx:
            repo = self.repos.jobs(tx)
            posting = await repo.get_posting(posting_id)
            if posting is None:
                raise NotFoundError("Job not found", code="JOB_NOT_FOUND")
            updated = replace(
                posting,
                decision=decision if decision is not None else posting.decision,
                starred=starred if starred is not None else posting.starred,
            )
            await repo.update_posting(updated)
            return updated

    # --- helpers ---------------------------------------------------------------------------

    async def _changed(self, user_id: UUID) -> None:
        if self.on_postings_changed is None:
            return
        try:
            await self.on_postings_changed(user_id)
        except Exception:  # matching is a follow-up: it must not fail an import or a run
            log.exception("postings_changed_hook_failed")

    async def _event(self, tx: Tx, run: DiscoveryRunRecord) -> None:
        await self.repos.events(tx).publish(
            run.user_id,
            "discovery.status",
            {
                "run_id": str(run.id),
                "status": run.status.value,
                "new": run.new,
                "updated": run.updated,
                "errors": len(run.errors),
            },
        )

    async def _audit(
        self,
        tx: Tx,
        user_id: UUID,
        action: str,
        target: str,
        outcome: str = "success",
        data: dict[str, Any] | None = None,
    ) -> None:
        await self.repos.audit(tx).append(
            AuditEntry(
                actor="user",
                action=action,
                outcome=outcome,
                user_id=user_id,
                target_type="job_source",
                target_id=target[:200],
                data=data or {},
            )
        )


def _host(url: str) -> str:
    return (urlsplit(url.strip()).hostname or "invalid")[:200]
