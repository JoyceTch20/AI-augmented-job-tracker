"""Application drafts: build from confirmed facts, check, render, let the user edit and approve.

Flow (the `prepare_application` workflow drives the first two steps):
1. `start` creates the draft and a workflow run.
2. The run's first node calls `build`: select facts, write the CV and letter, validate, compile.
   The run then pauses for review.
3. The user edits (`edit` creates a new version, rendered in the background) and approves
   (`approve`, which needs the exact versions shown, rendered, with no errors).
4. Approval or discard resumes the run, which finishes.
"""

import hashlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from pydantic import ValidationError

from careerpilot.builder.application.ports import (
    CompileError,
    DocumentCompiler,
    DraftRepository,
    EventPublisher,
    ObjectStorage,
    PdfReader,
    PostingSource,
    Renderer,
    RenderQueue,
    Workflows,
)
from careerpilot.builder.domain.content import (
    CvContent,
    LetterContent,
    LineOrigin,
    Template,
    lines_of,
)
from careerpilot.builder.domain.drafts import (
    DocKind,
    Draft,
    DraftStatus,
    DraftVersion,
    RenderStatus,
    ensure_approvable,
)
from careerpilot.builder.domain.pdfcheck import PdfFacts, check_pdf
from careerpilot.builder.domain.selection import build_cv, build_letter
from careerpilot.builder.domain.validation import validate_cv, validate_letter
from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.shared.application.transactions import Tx, TxFactory
from careerpilot.shared.clock import Clock, utcnow
from careerpilot.shared.errors import ConflictError, NotFoundError, ValidationFailedError
from careerpilot.shared.ids import uuid7

WORKFLOW = "prepare_application"
RENDER_TASK = "builder:render"
EVENT = "builder.status"


@dataclass(slots=True)
class BuilderService:
    tx: TxFactory
    drafts: Callable[[Tx], DraftRepository]
    knowledge: KnowledgeService
    postings: PostingSource
    renderer: Renderer
    compiler: DocumentCompiler
    pdf_reader: PdfReader
    storage: ObjectStorage
    events: Callable[[Tx], EventPublisher]
    queue: RenderQueue
    workflows: Workflows
    clock: Clock = utcnow
    # Told (user_id, posting_id, draft status) after each status change commits. Tracking
    # listens here; the builder does not know who listens.
    listeners: list[Callable[[UUID, UUID, str], Awaitable[None]]] = field(default_factory=list)

    # ----- starting ------------------------------------------------------------------------

    async def start(
        self,
        user_id: UUID,
        posting_id: UUID,
        *,
        language: Literal["en", "fr"],
        template: Template,
        max_pages: Literal[1, 2],
        replace: bool = False,
    ) -> Draft:
        await self.postings.posting(user_id, posting_id)  # 404 when not the user's job
        now = self.clock()
        async with self.tx(user_id) as tx:
            repo = self.drafts(tx)
            existing = await repo.active_for(posting_id)
            if existing is not None:
                if not replace:
                    raise ConflictError(
                        "There is already a draft for this job", code="DRAFT_EXISTS"
                    )
                if existing.status is DraftStatus.BUILDING:
                    raise ConflictError(
                        "The current draft is still being built", code="DRAFT_BUILDING"
                    )
                existing.status, existing.updated_at = DraftStatus.DISCARDED, now
                await repo.save(existing)
            draft = Draft(
                id=uuid7(),
                user_id=user_id,
                posting_id=posting_id,
                language=language,
                template=template.value,
                max_pages=max_pages,
                status=DraftStatus.BUILDING,
                created_at=now,
                updated_at=now,
            )
            await repo.add(draft)
        if existing is not None and existing.run_id:
            await self.workflows.resume(user_id, existing.run_id, "discard")
        return await self._start_run(user_id, draft)

    async def retry(self, user_id: UUID, draft_id: UUID) -> Draft:
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, draft_id, lock=True)
            if draft.status is not DraftStatus.FAILED:
                raise ConflictError(
                    "Only a failed draft can be built again", code="DRAFT_NOT_FAILED"
                )
            draft.status, draft.error, draft.updated_at = DraftStatus.BUILDING, None, self.clock()
            await self.drafts(tx).save(draft)
        return await self._start_run(user_id, draft)

    async def _start_run(self, user_id: UUID, draft: Draft) -> Draft:
        run_id = await self.workflows.start(user_id, draft.id)
        async with self.tx(user_id) as tx:
            draft.run_id = run_id
            await self.drafts(tx).save(draft)
        await self._publish(user_id, draft)
        return draft

    # ----- building (workflow node) ---------------------------------------------------------

    async def build(self, user_id: UUID, draft_id: UUID) -> dict[str, str]:
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, draft_id)
        if draft.status is not DraftStatus.BUILDING:
            # A resumed or repeated node: nothing to do.
            return {"status": draft.status.value}
        try:
            cv, letter = await self._write(user_id, draft)
            for version in (cv, letter):
                await self._render(user_id, version)
        except Exception as exc:
            async with self.tx(user_id) as tx:
                draft.status = DraftStatus.FAILED
                draft.error = getattr(exc, "code", None) or type(exc).__name__
                draft.updated_at = self.clock()
                await self.drafts(tx).save(draft)
            await self._publish(user_id, draft)
            raise
        async with self.tx(user_id) as tx:
            draft.status, draft.updated_at = DraftStatus.REVIEW, self.clock()
            await self.drafts(tx).save(draft)
        await self._publish(user_id, draft)
        return {"cv_version_id": str(cv.id), "letter_version_id": str(letter.id)}

    async def _write(self, user_id: UUID, draft: Draft) -> tuple[DraftVersion, DraftVersion]:
        facts = await self.knowledge.list_facts(user_id)
        profile = await self.knowledge.get_profile(user_id)
        posting = await self.postings.posting(user_id, draft.posting_id)
        today = self.clock().date()
        cv = build_cv(
            facts,
            profile,
            posting,
            language=draft.language,  # type: ignore[arg-type]
            template=Template(draft.template),
            max_pages=draft.max_pages,  # type: ignore[arg-type]
        )
        letter = build_letter(cv, facts, posting, today)
        cv_report = validate_cv(cv, facts, profile)
        letter_report = validate_letter(letter, facts, profile, posting)
        async with self.tx(user_id) as tx:
            repo = self.drafts(tx)
            cv_version = await self._new_version(
                repo, draft, DocKind.CV, cv, cv_report.to_json(), edited=False
            )
            letter_version = await self._new_version(
                repo, draft, DocKind.LETTER, letter, letter_report.to_json(), edited=False
            )
        return cv_version, letter_version

    async def _new_version(
        self,
        repo: DraftRepository,
        draft: Draft,
        kind: DocKind,
        content: CvContent | LetterContent,
        validation: dict[str, Any],
        *,
        edited: bool,
    ) -> DraftVersion:
        version = DraftVersion(
            id=uuid7(),
            user_id=draft.user_id,
            draft_id=draft.id,
            kind=kind,
            number=await repo.next_number(draft.id, kind),
            content=content.model_dump(mode="json"),
            content_sha256=content.sha256(),
            validation=validation,
            created_at=self.clock(),
            edited=edited,
        )
        await repo.add_version(version)
        return version

    # ----- rendering -----------------------------------------------------------------------

    async def render(self, user_id: UUID, version_id: UUID) -> None:
        """Background task for edited versions."""
        async with self.tx(user_id) as tx:
            version = await self.drafts(tx).get_version(version_id)
        if version is None or version.render_status is not RenderStatus.PENDING:
            return
        await self._render(user_id, version)
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, version.draft_id)
        await self._publish(user_id, draft)

    async def _render(self, user_id: UUID, version: DraftVersion) -> None:
        content: CvContent | LetterContent
        if version.kind is DocKind.CV:
            content = CvContent.model_validate(version.content)
            tex, max_pages = self.renderer.cv(content), content.max_pages
        else:
            content = LetterContent.model_validate(version.content)
            tex, max_pages = self.renderer.letter(content), 1
        try:
            result = await self.compiler.compile(tex)
        except CompileError as exc:
            version.render_status = RenderStatus.FAILED
            version.render_error = exc.code
        else:
            text = self.pdf_reader.read(result.pdf)
            checks = check_pdf(content, PdfFacts(text.pages, text.text, result.log), max_pages)
            key = f"generated/{user_id}/{version.id}.pdf"
            await self.storage.put(key, result.pdf)
            version.render_status = RenderStatus.READY
            version.render_error = None
            version.pdf_key = key
            version.pdf_sha256 = hashlib.sha256(result.pdf).hexdigest()
            version.pdf_pages = text.pages
            version.pdf_checks = [i.to_json() for i in checks]
        version.rendered_at = self.clock()
        async with self.tx(user_id) as tx:
            await self.drafts(tx).save_version(version)

    # ----- review ---------------------------------------------------------------------------

    async def edit(
        self, user_id: UUID, draft_id: UUID, kind: DocKind, content: dict[str, Any]
    ) -> DraftVersion:
        """Save the user's changes as a new version. Lines keep the "generated" mark only when
        they are exactly a line CareerPilot wrote; anything else is the user's own text."""
        model: CvContent | LetterContent
        try:
            model = (CvContent if kind is DocKind.CV else LetterContent).model_validate(content)
        except ValidationError as exc:
            raise ValidationFailedError(
                "The document is not valid: " + exc.errors()[0]["msg"], code="CONTENT_INVALID"
            ) from exc
        async with self.tx(user_id) as tx:
            repo = self.drafts(tx)
            draft = await self._load(tx, draft_id, lock=True)
            if draft.status is not DraftStatus.REVIEW:
                raise ConflictError("This draft cannot be edited now", code="DRAFT_NOT_IN_REVIEW")
            ours = {
                _line_key(line)
                for v in await repo.versions(draft_id, kind)
                for _, line in lines_of(_parse(v))
                if line.origin is LineOrigin.GENERATED
            }
            edited = False
            for _, line in lines_of(model):
                if line.origin is LineOrigin.GENERATED and _line_key(line) not in ours:
                    line.origin = LineOrigin.EDITED
                edited = edited or line.origin is LineOrigin.EDITED
            latest = await repo.latest(draft_id, kind)
            if latest is not None and latest.content_sha256 == model.sha256():
                # Nothing changed. A version whose PDF failed is rendered again.
                if latest.render_status is RenderStatus.FAILED:
                    latest.render_status, latest.render_error = RenderStatus.PENDING, None
                    await repo.save_version(latest)
                    rerender = latest
                else:
                    return latest
            else:
                rerender = None
        if rerender is not None:
            await self.queue.render(user_id, rerender.id)
            return rerender
        facts = await self.knowledge.list_facts(user_id)
        profile = await self.knowledge.get_profile(user_id)
        if isinstance(model, CvContent):
            report = validate_cv(model, facts, profile)
        else:
            posting = await self.postings.posting(user_id, draft.posting_id)
            report = validate_letter(model, facts, profile, posting)
        async with self.tx(user_id) as tx:
            version = await self._new_version(
                self.drafts(tx), draft, kind, model, report.to_json(), edited=edited
            )
        await self.queue.render(user_id, version.id)
        await self._publish(user_id, draft)
        return version

    async def approve(
        self,
        user_id: UUID,
        draft_id: UUID,
        *,
        cv_sha256: str,
        letter_sha256: str,
        acknowledge_warnings: bool,
    ) -> Draft:
        async with self.tx(user_id) as tx:
            repo = self.drafts(tx)
            draft = await self._load(tx, draft_id, lock=True)
            if draft.status is not DraftStatus.REVIEW:
                raise ConflictError(
                    "This draft is not waiting for review", code="DRAFT_NOT_IN_REVIEW"
                )
            cv = ensure_approvable(
                await repo.latest(draft_id, DocKind.CV), cv_sha256, acknowledge_warnings
            )
            letter = ensure_approvable(
                await repo.latest(draft_id, DocKind.LETTER), letter_sha256, acknowledge_warnings
            )
            now = self.clock()
            draft.status, draft.updated_at, draft.approved_at = DraftStatus.APPROVED, now, now
            draft.approved_cv_version_id, draft.approved_letter_version_id = cv.id, letter.id
            await repo.save(draft)
        if draft.run_id:
            await self.workflows.resume(user_id, draft.run_id, "approve")
        await self._publish(user_id, draft)
        return draft

    async def reopen(self, user_id: UUID, draft_id: UUID) -> Draft:
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, draft_id, lock=True)
            if draft.status is not DraftStatus.APPROVED:
                raise ConflictError(
                    "Only an approved draft can be reopened", code="DRAFT_NOT_APPROVED"
                )
            draft.status, draft.updated_at = DraftStatus.REVIEW, self.clock()
            draft.approved_cv_version_id = draft.approved_letter_version_id = None
            draft.approved_at = None
            await self.drafts(tx).save(draft)
        await self._publish(user_id, draft)
        return draft

    async def discard(self, user_id: UUID, draft_id: UUID) -> Draft:
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, draft_id, lock=True)
            if draft.status in (DraftStatus.BUILDING, DraftStatus.DISCARDED):
                raise ConflictError("This draft cannot be discarded now", code="DRAFT_BUSY")
            draft.status, draft.updated_at = DraftStatus.DISCARDED, self.clock()
            await self.drafts(tx).save(draft)
        if draft.run_id:
            await self.workflows.resume(user_id, draft.run_id, "discard")
        await self._publish(user_id, draft)
        return draft

    async def finish(self, user_id: UUID, draft_id: UUID, decision: str) -> dict[str, str]:
        """Last workflow node: report where the draft ended up."""
        async with self.tx(user_id) as tx:
            draft = await self._load(tx, draft_id)
        return {"decision": decision, "status": draft.status.value}

    # ----- reading --------------------------------------------------------------------------

    async def get(
        self, user_id: UUID, draft_id: UUID
    ) -> tuple[Draft, DraftVersion | None, DraftVersion | None]:
        async with self.tx(user_id) as tx:
            repo = self.drafts(tx)
            draft = await self._load(tx, draft_id)
            return (
                draft,
                await repo.latest(draft_id, DocKind.CV),
                await repo.latest(draft_id, DocKind.LETTER),
            )

    async def list_drafts(self, user_id: UUID, limit: int = 50) -> list[Draft]:
        async with self.tx(user_id) as tx:
            return await self.drafts(tx).list_drafts(limit)

    async def for_posting(self, user_id: UUID, posting_id: UUID) -> Draft | None:
        async with self.tx(user_id) as tx:
            return await self.drafts(tx).active_for(posting_id)

    async def versions(self, user_id: UUID, draft_id: UUID, kind: DocKind) -> list[DraftVersion]:
        async with self.tx(user_id) as tx:
            await self._load(tx, draft_id)
            return await self.drafts(tx).versions(draft_id, kind)

    async def version(self, user_id: UUID, draft_id: UUID, version_id: UUID) -> DraftVersion:
        async with self.tx(user_id) as tx:
            version = await self.drafts(tx).get_version(version_id)
        if version is None or version.draft_id != draft_id:
            raise NotFoundError("Version not found")
        return version

    async def pdf(
        self, user_id: UUID, draft_id: UUID, version_id: UUID
    ) -> tuple[DraftVersion, bytes]:
        version = await self.version(user_id, draft_id, version_id)
        if version.render_status is not RenderStatus.READY or not version.pdf_key:
            raise ConflictError("The PDF is not ready", code="NOT_RENDERED")
        data = await self.storage.get(version.pdf_key)
        if hashlib.sha256(data).hexdigest() != version.pdf_sha256:
            raise ConflictError("The stored PDF does not match its record", code="PDF_TAMPERED")
        return version, data

    # ----- internals ------------------------------------------------------------------------

    async def _load(self, tx: Tx, draft_id: UUID, *, lock: bool = False) -> Draft:
        draft = await self.drafts(tx).get(draft_id, lock=lock)
        if draft is None:
            raise NotFoundError("Draft not found")
        return draft

    async def _publish(self, user_id: UUID, draft: Draft) -> None:
        async with self.tx(user_id) as tx:
            await self.events(tx).publish(
                user_id, EVENT, {"draft_id": str(draft.id), "status": draft.status.value}
            )
        for listener in self.listeners:
            await listener(user_id, draft.posting_id, draft.status.value)


def _parse(version: DraftVersion) -> CvContent | LetterContent:
    model = CvContent if version.kind is DocKind.CV else LetterContent
    return model.model_validate(version.content)


def _line_key(line: Any) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    return (line.text, line.kind.value, tuple((s.kind.value, s.ref) for s in line.sources))
