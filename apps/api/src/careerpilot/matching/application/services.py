"""Matching use cases: one job's compatibility, refreshing all of a user's jobs, the preset.

A stored result stays valid while two hashes are unchanged: the user's side (confirmed facts,
profile, preferences, preset, engine and config versions, and the month, since ongoing jobs
grow) and the posting's text. Anything else is recomputed; computing is cheap and local.
"""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import structlog

from careerpilot.jobs.application.services import JobsService
from careerpilot.jobs.domain.postings import Posting
from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.knowledge.domain.facts import PROTECTED
from careerpilot.knowledge.domain.profile import PreferenceFields, ProfileFields
from careerpilot.matching.application.ports import (
    EventPublisher,
    MatchQueue,
    MatchRecord,
    MatchRepository,
)
from careerpilot.matching.domain.candidate import Candidate, build_candidate
from careerpilot.matching.domain.requirements import EXTRACTOR_VERSION, read_requirements
from careerpilot.matching.domain.scoring import (
    CONFIG_VERSION,
    DEFAULT_PRESET,
    ENGINE_VERSION,
    PRESETS,
    PostingView,
    compute_match,
)
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import utcnow
from careerpilot.shared.errors import ValidationFailedError
from careerpilot.shared.hashing import payload_sha256

log = structlog.get_logger(__name__)

REFRESH_TASK = "matching:refresh"
MAX_POSTINGS = 2000


@dataclass(frozen=True, slots=True)
class MatchRepos:
    matches: Callable[[Tx], MatchRepository]
    events: Callable[[Tx], EventPublisher]


@dataclass(frozen=True, slots=True)
class _UserSide:
    candidate: Candidate
    profile: ProfileFields
    prefs: PreferenceFields
    preset: str
    hash: str


@dataclass(frozen=True, slots=True)
class RefreshStatus:
    stale: int
    total: int
    queued: bool


def posting_hash(p: Posting) -> str:
    return payload_sha256(
        [p.title, p.company, p.description, p.location, p.remote.value, p.employment_type]
    )


@dataclass(slots=True)
class MatchingService:
    tx: TxFactory
    repos: MatchRepos
    knowledge: KnowledgeService
    jobs: JobsService
    queue: MatchQueue
    clock: Callable[[], datetime] = utcnow

    # --- settings -----------------------------------------------------------------------

    async def get_preset(self, user_id: UUID) -> str:
        async with self.tx(user_id) as tx:
            preset = await self.repos.matches(tx).get_preset()
        return preset if preset in PRESETS else DEFAULT_PRESET

    async def set_preset(self, user_id: UUID, preset: str) -> str:
        if preset not in PRESETS:
            raise ValidationFailedError("Unknown preset", code="PRESET_UNKNOWN")
        async with self.tx(user_id) as tx:
            await self.repos.matches(tx).set_preset(preset, self.clock())
        await self.queue.request_refresh(user_id)
        return preset

    # --- one job ------------------------------------------------------------------------

    async def match(self, user_id: UUID, posting_id: UUID) -> MatchRecord:
        """The job's result, recomputed first if anything it depends on changed."""
        posting = await self.jobs.get_posting(user_id, posting_id)  # 404 if not theirs
        side = await self._user_side(user_id)
        async with self.tx(user_id) as tx:
            stored = await self.repos.matches(tx).get(posting_id)
        if (
            stored is not None
            and stored.profile_hash == side.hash
            and stored.posting_hash == posting_hash(posting)
        ):
            return stored
        record = self._compute(posting, side)
        async with self.tx(user_id) as tx:
            await self.repos.matches(tx).save([record])
        await self.jobs.record_match_summaries(
            user_id, [(posting_id, record.score, record.confidence)]
        )
        return record

    # --- all jobs -----------------------------------------------------------------------

    async def status(self, user_id: UUID) -> tuple[int, int]:
        """(stale, total) over the user's open jobs."""
        side = await self._user_side(user_id)
        postings = await self.jobs.open_postings(user_id, MAX_POSTINGS)
        async with self.tx(user_id) as tx:
            hashes = await self.repos.matches(tx).hashes()
        stale = sum(1 for p in postings if hashes.get(p.id) != (side.hash, posting_hash(p)))
        return stale, len(postings)

    async def request_refresh(self, user_id: UUID) -> RefreshStatus:
        stale, total = await self.status(user_id)
        queued = await self.queue.request_refresh(user_id) if stale else False
        return RefreshStatus(stale, total, queued)

    async def refresh(self, user_id: UUID) -> int:
        """Worker step: recompute every open job whose result is missing or out of date."""
        side = await self._user_side(user_id)
        postings = await self.jobs.open_postings(user_id, MAX_POSTINGS)
        async with self.tx(user_id) as tx:
            hashes = await self.repos.matches(tx).hashes()
        records = [
            self._compute(p, side)
            for p in postings
            if hashes.get(p.id) != (side.hash, posting_hash(p))
        ]
        if records:
            async with self.tx(user_id) as tx:
                await self.repos.matches(tx).save(records)
            await self.jobs.record_match_summaries(
                user_id, [(r.posting_id, r.score, r.confidence) for r in records]
            )
        async with self.tx(user_id) as tx:
            await self.repos.events(tx).publish(
                user_id, "matching.status", {"updated": len(records), "total": len(postings)}
            )
        log.info("matching_refreshed", updated=len(records), total=len(postings))
        return len(records)

    async def on_postings_changed(self, user_id: UUID) -> None:
        """Hook for jobs: new or changed postings need scores."""
        await self.queue.request_refresh(user_id)

    # --- helpers ------------------------------------------------------------------------

    async def _user_side(self, user_id: UUID) -> _UserSide:
        facts = await self.knowledge.list_facts(user_id)
        profile = await self.knowledge.get_profile(user_id)
        prefs = await self.knowledge.get_preferences(user_id)
        preset = await self.get_preset(user_id)
        today = self.clock().date()
        used = sorted(
            (f for f in facts if f.origin.provenance in PROTECTED), key=lambda f: str(f.id)
        )
        fingerprint: dict[str, Any] = {
            "facts": [[str(f.id), f.snapshot()["data"]] for f in used],
            "profile": profile.model_dump(mode="json"),
            "preferences": prefs.model_dump(mode="json"),
            "preset": preset,
            "versions": [ENGINE_VERSION, CONFIG_VERSION, EXTRACTOR_VERSION],
            "month": today.strftime("%Y-%m"),
        }
        return _UserSide(
            build_candidate(used, today),
            profile,
            prefs,
            preset,
            payload_sha256(fingerprint),
        )

    def _compute(self, posting: Posting, side: _UserSide) -> MatchRecord:
        req = read_requirements(
            title=posting.title,
            description=posting.description,
            location=posting.location,
            employment_type=posting.employment_type,
        )
        view = PostingView(
            posting.title,
            posting.company,
            posting.description,
            posting.location,
            posting.remote.value,
            posting.employment_type,
        )
        result = compute_match(view, req, side.candidate, side.profile, side.prefs, side.preset)
        body = result.to_json()
        body["requirements"] = {
            "min_years": req.min_years,
            "degree_level": req.degree_level,
            "degree_mandatory": req.degree_mandatory,
            "languages": [asdict(lang) for lang in req.languages],
            "work_permit_required": req.work_permit_required,
            "contract": req.contract.value if req.contract else None,
            "seniority": req.seniority.value if req.seniority else None,
            "country": req.country,
        }
        return MatchRecord(
            posting_id=posting.id,
            score=result.score,
            confidence=result.confidence,
            preset=result.preset,
            result=body,
            profile_hash=side.hash,
            posting_hash=posting_hash(posting),
            updated_at=self.clock(),
        )
