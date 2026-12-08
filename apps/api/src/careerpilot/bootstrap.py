"""Composition root: the only place that wires concrete adapters to application services."""

import hashlib
import shutil
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import UUID

import httpx
import procrastinate
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.account.application.ports import Integration
from careerpilot.account.application.services import AccountService
from careerpilot.account.infrastructure.sql import SqlDataReader, SqlPurger
from careerpilot.builder.application.ports import DocumentCompiler
from careerpilot.builder.application.services import BuilderService
from careerpilot.builder.domain.drafts import DraftVersion
from careerpilot.builder.domain.selection import Posting as DraftPosting
from careerpilot.builder.infrastructure.pdf import PypdfReader
from careerpilot.builder.infrastructure.queue import (
    BUILDER_SERVICE_KEY,
    ProcrastinateRenderQueue,
    register_builder_tasks,
)
from careerpilot.builder.infrastructure.renderer import LatexRenderer
from careerpilot.builder.infrastructure.repositories import SqlDraftRepository
from careerpilot.builder.infrastructure.tectonic import TectonicCompiler
from careerpilot.documents.application.ports import MalwareScanner, TextExtractor
from careerpilot.documents.application.services import DocumentRepos, DocumentService
from careerpilot.documents.domain.files import DocumentKind
from careerpilot.documents.infrastructure.queue import (
    DOCUMENT_SERVICE_KEY,
    register_document_tasks,
)
from careerpilot.documents.infrastructure.repositories import SqlDocumentRepository
from careerpilot.documents.infrastructure.scanner import ClamdScanner, NoScanner
from careerpilot.documents.infrastructure.storage import FilesystemStorage
from careerpilot.documents.infrastructure.text_extraction import SubprocessTextExtractor
from careerpilot.extraction.application.ports import FactExtractor
from careerpilot.extraction.application.services import ExtractionRepos, ExtractionService
from careerpilot.extraction.infrastructure.claude import ClaudeFactExtractor
from careerpilot.extraction.infrastructure.queue import (
    EXTRACTION_SERVICE_KEY,
    register_extraction_tasks,
)
from careerpilot.extraction.infrastructure.repositories import SqlExtractionRepository
from careerpilot.governance.application.services import GovernanceService
from careerpilot.governance.domain.approvals import Approval, ApprovalDecision, ApprovalStatus
from careerpilot.governance.domain.gates import GateResult, Violation
from careerpilot.governance.domain.gates import Severity as GateSeverity
from careerpilot.governance.infrastructure.repositories import (
    SQL_GOVERNANCE_REPOS,
    NoCaps,
    NoIntegrations,
    SqlAuditLog,
)
from careerpilot.identity.application.ports import OidcProvider
from careerpilot.identity.application.services import AuthService
from careerpilot.identity.domain.model import LockoutPolicy, SessionPolicy
from careerpilot.identity.infrastructure.google import GoogleOidcProvider
from careerpilot.identity.infrastructure.repositories import SQL_IDENTITY_REPOS, Argon2Hasher
from careerpilot.jobs.application.services import JobRepos, JobsService
from careerpilot.jobs.infrastructure.http import public_client
from careerpilot.jobs.infrastructure.queue import JOBS_SERVICE_KEY, register_job_tasks
from careerpilot.jobs.infrastructure.repositories import SqlDueUsers, SqlJobRepository
from careerpilot.jobs.infrastructure.sources import AtsReader, UrlReader
from careerpilot.knowledge.application.services import KnowledgeService
from careerpilot.knowledge.domain.facts import PROTECTED, FactKind
from careerpilot.knowledge.infrastructure.repositories import SQL_KNOWLEDGE_REPOS
from careerpilot.mail.application.ports import MailApi, OAuthClient
from careerpilot.mail.application.services import MailService
from careerpilot.mail.infrastructure.crypto import EnvelopeCipher
from careerpilot.mail.infrastructure.google import GmailApi, GoogleMailOAuth
from careerpilot.mail.infrastructure.repositories import SqlConnectionRepository
from careerpilot.matching.application.services import MatchingService, MatchRepos
from careerpilot.matching.infrastructure.queue import (
    MATCHING_SERVICE_KEY,
    ProcrastinateMatchQueue,
    register_matching_tasks,
)
from careerpilot.matching.infrastructure.repositories import SqlMatchRepository
from careerpilot.orchestration.application.services import WorkflowService
from careerpilot.orchestration.infrastructure.engine import LangGraphEngine
from careerpilot.orchestration.infrastructure.queue import (
    SERVICE_KEY,
    ProcrastinateQueue,
    build_queue_app,
)
from careerpilot.orchestration.infrastructure.repositories import (
    SQL_ORCHESTRATION_REPOS,
    SqlActivityFeed,
)
from careerpilot.orchestration.infrastructure.workflows.demo_approval import DemoApprovalWorkflow
from careerpilot.orchestration.infrastructure.workflows.prepare_application import (
    PrepareApplicationWorkflow,
)
from careerpilot.outreach.application.ports import ApprovalInfo, AuthOutcome, Executor
from careerpilot.outreach.application.services import OutreachService
from careerpilot.outreach.domain.context import Attachment, OutreachContext, Sender
from careerpilot.outreach.infrastructure.queue import (
    OUTREACH_SERVICE_KEY,
    ProcrastinateSendQueue,
    register_outreach_tasks,
)
from careerpilot.outreach.infrastructure.repositories import SqlOutreachRepository
from careerpilot.settings import Settings, gmail_redirect_uri, google_redirect_uri
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.errors import ConflictError, NotFoundError, ValidationFailedError
from careerpilot.shared.infrastructure.db import Database, SqlTx
from careerpilot.shared.infrastructure.pg import libpq_url
from careerpilot.shared.logging import get_logger
from careerpilot.tracking.application.ports import (
    ApplicantInfo,
    DocInfo,
    DraftInfo,
    JobInfo,
)
from careerpilot.tracking.application.services import TrackingService
from careerpilot.tracking.infrastructure.repositories import SqlTrackingRepository


@dataclass(slots=True)
class Container:
    settings: Settings
    db: Database
    auth: AuthService
    governance: GovernanceService
    knowledge: KnowledgeService
    documents: DocumentService
    extraction: ExtractionService
    jobs: JobsService
    matching: MatchingService
    builder: BuilderService
    tracking: TrackingService
    account: AccountService
    mail: MailService
    outreach: OutreachService
    workflows: WorkflowService
    queue_app: procrastinate.App
    checkpoint_pool: AsyncConnectionPool[AsyncConnection[DictRow]]
    engine: LangGraphEngine
    http: httpx.AsyncClient = field(default_factory=httpx.AsyncClient)
    # Reads job sources: public addresses only (jobs/infrastructure/http.py).
    public_http: httpx.AsyncClient = field(default_factory=public_client)

    async def start(self) -> None:
        await self.checkpoint_pool.open()
        self.engine.use_checkpointer(AsyncPostgresSaver(self.checkpoint_pool))
        await self.queue_app.open_async()

    async def stop(self) -> None:
        await self.queue_app.close_async()
        await self.checkpoint_pool.close()
        await self.http.aclose()
        await self.public_http.aclose()
        await self.db.dispose()

    async def run_worker(self, **options: object) -> None:
        """Process queued jobs (blocks unless wait=False)."""
        await self.queue_app.run_worker_async(
            additional_context={
                SERVICE_KEY: self.workflows,
                DOCUMENT_SERVICE_KEY: self.documents,
                EXTRACTION_SERVICE_KEY: self.extraction,
                JOBS_SERVICE_KEY: self.jobs,
                MATCHING_SERVICE_KEY: self.matching,
                BUILDER_SERVICE_KEY: self.builder,
                OUTREACH_SERVICE_KEY: self.outreach,
            },
            **options,  # type: ignore[arg-type]
        )


def _oidc_providers(settings: Settings, http: httpx.AsyncClient) -> dict[str, OidcProvider]:
    providers: dict[str, OidcProvider] = {}
    secret = settings.google_client_secret
    if settings.google_client_id and secret and secret.get_secret_value():
        providers["google"] = GoogleOidcProvider(
            client_id=settings.google_client_id,
            client_secret=secret.get_secret_value(),
            redirect_uri=google_redirect_uri(settings),
            http=http,
        )
    return providers


def _session(tx: Tx) -> AsyncSession:
    return cast(SqlTx, tx).session


def _scanner(settings: Settings) -> MalwareScanner:
    if settings.clamav_host:
        return ClamdScanner(settings.clamav_host, settings.clamav_port)
    if settings.env == "prod":
        raise RuntimeError("CP_CLAMAV_HOST is required in production: uploads must be scanned")
    get_logger("bootstrap").warning("uploads_not_scanned", reason="CP_CLAMAV_HOST is not set")
    return NoScanner()


def _fact_extractor(settings: Settings) -> FactExtractor | None:
    key = settings.anthropic_api_key
    if key is None or not key.get_secret_value():
        get_logger("bootstrap").info("ai_disabled", reason="CP_ANTHROPIC_API_KEY is not set")
        return None
    return ClaudeFactExtractor(
        api_key=key.get_secret_value(), model=settings.llm_model, effort=settings.llm_effort
    )


@dataclass(frozen=True, slots=True)
class _MailIntegrations:
    """Governance's view of connected integrations."""

    mail: MailService

    async def is_connected(self, user_id: UUID, provider: str) -> bool:
        return provider == "gmail" and await self.mail.is_connected(user_id)


@dataclass(frozen=True, slots=True)
class _SendCaps:
    outreach: OutreachService

    async def within_caps(self, user_id: UUID, action: str) -> bool:
        if action == "email.send":
            return await self.outreach.within_send_cap(user_id)
        return True


@dataclass(frozen=True, slots=True)
class _OutreachContexts:
    """Outreach's view of an application: the job, your profile, the approved documents."""

    tracking: TrackingService
    jobs: JobsService
    builder: BuilderService
    knowledge: KnowledgeService

    async def context(self, user_id: UUID, application_id: UUID) -> OutreachContext:
        app = await self.tracking.get(user_id, application_id)  # 404 when not yours
        posting = await self.jobs.get_posting(user_id, app.posting_id)
        profile = (await self.knowledge.get_profile(user_id)).model_dump(mode="json")
        attachments: tuple[Attachment, ...] = ()
        draft = await self.builder.for_posting(user_id, app.posting_id)
        if (
            draft is not None
            and draft.status.value == "approved"
            and draft.approved_cv_version_id
            and draft.approved_letter_version_id
        ):
            cv = await self.builder.version(user_id, draft.id, draft.approved_cv_version_id)
            letter = await self.builder.version(user_id, draft.id, draft.approved_letter_version_id)
            if cv.pdf_sha256 and letter.pdf_sha256:
                attachments = (
                    Attachment("cv", draft.id, cv.id, cv.pdf_sha256),
                    Attachment("letter", draft.id, letter.id, letter.pdf_sha256),
                )
        return OutreachContext(
            application_id=app.id,
            application_status=app.status.value,
            submitted_at=app.submitted_at,
            job_title=posting.title,
            company=posting.company,
            posting_text=posting.description,
            apply_url=posting.apply_url,
            sender=Sender(
                first_name=profile.get("first_name"),
                last_name=profile.get("last_name"),
                headline=profile.get("headline"),
                email=profile.get("email_public"),
                phone=profile.get("phone"),
                linkedin_url=profile.get("linkedin_url"),
                website_url=profile.get("website_url"),
            ),
            attachments=attachments,
        )


@dataclass(frozen=True, slots=True)
class _OutreachPdfs:
    builder: BuilderService

    async def read(self, user_id: UUID, attachment: Attachment) -> bytes:
        version, data = await self.builder.pdf(user_id, attachment.draft_id, attachment.version_id)
        digest = hashlib.sha256(data).hexdigest()
        if version.pdf_sha256 != attachment.sha256 or digest != attachment.sha256:
            raise ConflictError(
                "An attached PDF changed since it was approved", code="ATTACHMENT_CHANGED"
            )
        return data


@dataclass(frozen=True, slots=True)
class _OutreachApprovals:
    """Outreach's view of governance: authorize, execute once, inspect, withdraw."""

    governance: GovernanceService

    async def authorize(
        self,
        user_id: UUID,
        action: str,
        payload: dict[str, Any],
        *,
        preview: dict[str, Any],
        gates_passed: bool,
    ) -> AuthOutcome:
        gates = (
            ()
            if gates_passed
            else (GateResult("outreach_message", (Violation("HAS_ERRORS", GateSeverity.BLOCK),)),)
        )
        out = await self.governance.authorize(
            user_id, action, payload, actor="agent:outreach", preview=preview, gate_results=gates
        )
        return AuthOutcome(
            kind=out.decision.kind.value,
            reason=out.decision.reason.value if out.decision.reason else None,
            approval_id=out.approval_id,
        )

    async def execute(self, user_id: UUID, approval_id: UUID, executor: Executor) -> dict[str, Any]:
        return await self.governance.execute_approved(
            user_id, approval_id, executor, actor="agent:outreach"
        )

    async def info(self, user_id: UUID, approval_id: UUID) -> ApprovalInfo | None:
        try:
            a = await self.governance.get_approval(user_id, approval_id)
        except NotFoundError:
            return None
        return ApprovalInfo(a.display_status(datetime.now(UTC)), a.payload_sha256)

    async def reject(self, user_id: UUID, approval_id: UUID, payload_sha256: str) -> None:
        await self.governance.decide_approval(
            user_id, approval_id, ApprovalDecision.REJECT, payload_sha256, "Withdrawn by you"
        )


def _mail_oauth(settings: Settings, http: httpx.AsyncClient) -> OAuthClient | None:
    secret = settings.google_client_secret
    if not (settings.google_client_id and secret and secret.get_secret_value()):
        return None
    return GoogleMailOAuth(
        client_id=settings.google_client_id,
        client_secret=secret.get_secret_value(),
        redirect_uri=gmail_redirect_uri(settings),
        http=http,
    )


_NO_EXTRACTOR = object()


@dataclass(frozen=True, slots=True)
class _JobPostings:
    """The builder's view of a job (jobs stays unaware of the builder)."""

    jobs: JobsService

    async def posting(self, user_id: UUID, posting_id: UUID) -> DraftPosting:
        p = await self.jobs.get_posting(user_id, posting_id)
        return DraftPosting(
            title=p.title, company=p.company, description=p.description, location=p.location
        )


@dataclass(frozen=True, slots=True)
class _DraftRuns:
    """The builder's view of orchestration: start and resume `prepare_application` runs."""

    workflows: WorkflowService

    async def start(self, user_id: UUID, draft_id: UUID) -> UUID:
        run = await self.workflows.start(
            user_id, PrepareApplicationWorkflow.name, {"draft_id": str(draft_id)}
        )
        return run.id

    async def resume(self, user_id: UUID, run_id: UUID, decision: str) -> bool:
        return await self.workflows.request_resume(user_id, run_id, decision)


@dataclass(frozen=True, slots=True)
class _TrackedJobs:
    """Tracking's view of a job."""

    jobs: JobsService

    async def job(self, user_id: UUID, posting_id: UUID) -> JobInfo:
        p = await self.jobs.get_posting(user_id, posting_id)
        return JobInfo(
            id=p.id,
            title=p.title,
            company=p.company,
            location=p.location,
            apply_url=p.apply_url,
            sources=tuple(
                dict.fromkeys([p.discovered_via.value, *(s.source.value for s in p.sources)])
            ),
            open=p.status.value == "open",
        )


def _doc_info(v: DraftVersion | None) -> DocInfo | None:
    if v is None:
        return None
    return DocInfo(
        version_id=v.id,
        number=v.number,
        pdf_ready=v.render_status.value == "ready",
        pdf_sha256=v.pdf_sha256,
    )


@dataclass(frozen=True, slots=True)
class _TrackedDrafts:
    """Tracking's view of the builder: the live draft for a job, approved versions first."""

    builder: BuilderService

    async def for_posting(self, user_id: UUID, posting_id: UUID) -> DraftInfo | None:
        draft = await self.builder.for_posting(user_id, posting_id)
        if draft is None:
            return None
        cv: DraftVersion | None
        letter: DraftVersion | None
        if draft.approved_cv_version_id and draft.approved_letter_version_id:
            cv = await self.builder.version(user_id, draft.id, draft.approved_cv_version_id)
            letter = await self.builder.version(user_id, draft.id, draft.approved_letter_version_id)
        else:
            _, cv, letter = await self.builder.get(user_id, draft.id)
        return DraftInfo(
            id=draft.id,
            status=draft.status.value,
            language=draft.language,
            template=draft.template,
            approved_at=draft.approved_at,
            cv=_doc_info(cv),
            letter=_doc_info(letter),
        )


_LANGUAGE_NAMES = {
    "en": "English",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "nl": "Dutch",
    "ar": "Arabic",
    "zh": "Chinese",
    "ja": "Japanese",
}


@dataclass(frozen=True, slots=True)
class _Applicant:
    """Tracking's view of knowledge: profile, preferences and languages (confirmed only)."""

    knowledge: KnowledgeService

    async def info(self, user_id: UUID) -> ApplicantInfo:
        profile = await self.knowledge.get_profile(user_id)
        prefs = await self.knowledge.get_preferences(user_id)
        languages = []
        for fact in await self.knowledge.list_facts(user_id, FactKind.LANGUAGE):
            if fact.origin.provenance not in PROTECTED:
                continue
            data = fact.fields.model_dump(mode="json")
            name = _LANGUAGE_NAMES.get(data["language"], data["language"])
            languages.append(f"{name} ({data['level']})" if data.get("level") else name)
        return ApplicantInfo(
            profile=profile.model_dump(mode="json"),
            preferences=prefs.model_dump(mode="json"),
            languages=languages,
        )


@dataclass(frozen=True, slots=True)
class _EvidenceFiles:
    """A proof of submission must be one of your documents, uploaded as `evidence`."""

    documents: DocumentService

    async def check(self, user_id: UUID, document_id: UUID) -> None:
        view = await self.documents.get(user_id, document_id)  # 404 when not yours
        if view.document.kind is not DocumentKind.EVIDENCE:
            raise ValidationFailedError(
                "Upload the proof as an evidence document", code="NOT_EVIDENCE"
            )


def _ai_detail(configured: bool, consent: bool) -> str:
    if not configured:
        return "No AI provider key on this server: CV reading is off."
    return "You agreed to the notice." if consent else "Needs your consent."


@dataclass(frozen=True, slots=True)
class _Integrations:
    """What is connected or configured, for the settings page. Never a secret or a path."""

    settings: Settings
    auth: AuthService
    extraction: ExtractionService
    mail: MailService
    scanned: bool

    async def integrations(self, user_id: UUID) -> list[Integration]:
        methods = await self.auth.sign_in_methods(user_id)
        gmail = await self.mail.status(user_id)
        ai = await self.extraction.status(user_id)
        google = "google" in methods
        tectonic = shutil.which(self.settings.tectonic_bin) is not None
        return [
            Integration(
                "google",
                "Sign in with Google",
                "connected" if google else "not_connected",
                "Linked to your account." if google else "You sign in with a password.",
            ),
            Integration(
                "gmail",
                "Gmail",
                (
                    "not_configured"
                    if not self.mail.enabled
                    else gmail.status.value
                    if gmail
                    else "not_connected"
                ),
                (
                    "Not set up on this server: copy emails or open them in your mail app."
                    if not self.mail.enabled
                    else f"{gmail.account_email}. Drafts only; each send needs your approval."
                    if gmail and gmail.status.value == "connected"
                    else "Access was withdrawn: reconnect to use Gmail."
                    if gmail
                    else "Connect to create drafts in Gmail and send after your approval."
                ),
            ),
            Integration(
                "ai",
                "AI reading of CVs (Claude)",
                "configured" if ai.configured else "not_configured",
                (
                    (
                        "You agreed to the notice."
                        if ai.consent_granted_at
                        else "Needs your consent."
                    )
                    if ai.configured
                    else "No AI provider key on this server: CV reading is off."
                ),
            ),
            Integration(
                "pdf",
                "PDF compiler (Tectonic)",
                "configured" if tectonic else "not_configured",
                "CVs and letters can be compiled." if tectonic else "PDFs cannot be made yet.",
            ),
            Integration(
                "scanner",
                "Malware scanner (ClamAV)",
                "configured" if self.scanned else "not_configured",
                "Uploads are scanned."
                if self.scanned
                else "Development mode: uploads are not scanned.",
            ),
        ]


def build_container(
    settings: Settings,
    *,
    queue_connector: procrastinate.BaseConnector | None = None,
    oidc_providers: Mapping[str, OidcProvider] | None = None,
    scanner: MalwareScanner | None = None,
    extractor: TextExtractor | None = None,
    fact_extractor: FactExtractor | object | None = _NO_EXTRACTOR,
    public_http: httpx.AsyncClient | None = None,
    compiler: DocumentCompiler | None = None,
    mail_oauth: OAuthClient | object | None = _NO_EXTRACTOR,
    mail_api: MailApi | None = None,
) -> Container:
    db = Database(settings.database_url)
    # Outbound HTTP: no redirects followed, bounded timeouts (callers may tighten further).
    http = httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(10.0))
    auth = AuthService(
        tx=db.transaction,
        repos=SQL_IDENTITY_REPOS,
        hasher=Argon2Hasher(),
        policy=SessionPolicy(
            idle=timedelta(days=settings.session_idle_days),
            absolute=timedelta(days=settings.session_absolute_days),
        ),
        lockout=LockoutPolicy(
            max_failures=settings.login_max_failures,
            window=timedelta(minutes=settings.login_lockout_minutes),
        ),
        providers=dict(
            oidc_providers if oidc_providers is not None else _oidc_providers(settings, http)
        ),
    )
    governance = GovernanceService(
        tx=db.transaction,
        repos=SQL_GOVERNANCE_REPOS,
        integrations=NoIntegrations(),
        caps=NoCaps(),
        approval_ttl=timedelta(hours=settings.approval_ttl_hours),
    )

    queue_app = build_queue_app(
        queue_connector or procrastinate.PsycopgConnector(conninfo=libpq_url(settings.database_url))
    )
    register_document_tasks(queue_app)
    register_extraction_tasks(queue_app)
    register_job_tasks(queue_app)
    register_matching_tasks(queue_app)
    register_builder_tasks(queue_app)
    register_outreach_tasks(queue_app)
    checkpoint_pool: AsyncConnectionPool[AsyncConnection[DictRow]] = AsyncConnectionPool(
        libpq_url(settings.database_url),
        open=False,
        min_size=1,
        max_size=5,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": "-c search_path=langgraph",
        },
    )
    prepare_application = PrepareApplicationWorkflow()
    engine = LangGraphEngine(
        {w.name: w for w in (DemoApprovalWorkflow(governance), prepare_application)}
    )
    workflows = WorkflowService(
        tx=db.transaction,
        repos=SQL_ORCHESTRATION_REPOS,
        queue=ProcrastinateQueue(queue_app),
        engine=engine,
    )
    governance.decision_listeners.append(workflows.on_approval_decided)
    knowledge = KnowledgeService(tx=db.transaction, repos=SQL_KNOWLEDGE_REPOS)
    storage = FilesystemStorage(settings.storage_dir)
    documents = DocumentService(
        tx=db.transaction,
        repos=DocumentRepos(
            documents=lambda tx: SqlDocumentRepository(_session(tx)),
            events=lambda tx: SqlActivityFeed(_session(tx)),
            audit=lambda tx: SqlAuditLog(_session(tx)),
        ),
        storage=storage,
        scanner=scanner or _scanner(settings),
        extractor=extractor or SubprocessTextExtractor(),
        queue=ProcrastinateQueue(queue_app),
    )
    extraction = ExtractionService(
        tx=db.transaction,
        repos=ExtractionRepos(
            runs=lambda tx: SqlExtractionRepository(_session(tx)),
            events=lambda tx: SqlActivityFeed(_session(tx)),
            audit=lambda tx: SqlAuditLog(_session(tx)),
        ),
        documents=documents,
        knowledge=knowledge,
        extractor=(
            _fact_extractor(settings)
            if fact_extractor is _NO_EXTRACTOR
            else cast(FactExtractor | None, fact_extractor)
        ),
        queue=ProcrastinateQueue(queue_app),
        monthly_budget_microusd=round(settings.llm_monthly_budget_usd * 1_000_000),
    )
    public_http = public_http or public_client()
    ats = AtsReader(public_http)
    jobs = JobsService(
        tx=db.transaction,
        repos=JobRepos(
            jobs=lambda tx: SqlJobRepository(_session(tx)),
            events=lambda tx: SqlActivityFeed(_session(tx)),
            audit=lambda tx: SqlAuditLog(_session(tx)),
        ),
        boards=ats,
        pages=UrlReader(public_http, ats),
        knowledge=knowledge,
        queue=ProcrastinateQueue(queue_app),
        due=SqlDueUsers(db),
    )
    matching = MatchingService(
        tx=db.transaction,
        repos=MatchRepos(
            matches=lambda tx: SqlMatchRepository(_session(tx)),
            events=lambda tx: SqlActivityFeed(_session(tx)),
        ),
        knowledge=knowledge,
        jobs=jobs,
        queue=ProcrastinateMatchQueue(queue_app),
    )
    # New or changed postings get their scores in the background (jobs knows only a hook).
    jobs.on_postings_changed = matching.on_postings_changed
    builder = BuilderService(
        tx=db.transaction,
        drafts=lambda tx: SqlDraftRepository(_session(tx)),
        knowledge=knowledge,
        postings=_JobPostings(jobs),
        renderer=LatexRenderer(),
        compiler=compiler
        or TectonicCompiler(
            binary=settings.tectonic_bin,
            only_cached=settings.tectonic_only_cached,
            timeout_s=settings.tectonic_timeout_seconds,
        ),
        pdf_reader=PypdfReader(),
        storage=storage,
        events=lambda tx: SqlActivityFeed(_session(tx)),
        queue=ProcrastinateRenderQueue(queue_app),
        workflows=_DraftRuns(workflows),
    )
    prepare_application.steps = builder
    tracking = TrackingService(
        tx=db.transaction,
        repo=lambda tx: SqlTrackingRepository(_session(tx)),
        jobs=_TrackedJobs(jobs),
        drafts=_TrackedDrafts(builder),
        applicant=_Applicant(knowledge),
        evidence=_EvidenceFiles(documents),
        events=lambda tx: SqlActivityFeed(_session(tx)),
        audit=lambda tx: SqlAuditLog(_session(tx)),
    )
    # Applications follow their draft (the builder only knows it has a listener).
    builder.listeners.append(tracking.on_draft_status)
    token_keys = settings.token_keys.get_secret_value() if settings.token_keys else None
    mail = MailService(
        tx=db.transaction,
        repo=lambda tx: SqlConnectionRepository(_session(tx)),
        audit=lambda tx: SqlAuditLog(_session(tx)),
        cipher=EnvelopeCipher.from_spec(token_keys),
        oauth=(
            _mail_oauth(settings, http)
            if mail_oauth is _NO_EXTRACTOR
            else cast(OAuthClient | None, mail_oauth)
        ),
        api=mail_api or GmailApi(http),
    )
    outreach = OutreachService(
        tx=db.transaction,
        repo=lambda tx: SqlOutreachRepository(_session(tx)),
        audit=lambda tx: SqlAuditLog(_session(tx)),
        events=lambda tx: SqlActivityFeed(_session(tx)),
        contexts=_OutreachContexts(tracking, jobs, builder, knowledge),
        pdfs=_OutreachPdfs(builder),
        mailbox=mail,
        approvals=_OutreachApprovals(governance),
        queue=ProcrastinateSendQueue(queue_app),
    )
    governance.integrations = _MailIntegrations(mail)
    governance.caps = _SendCaps(outreach)

    async def _outreach_decided(approval: Approval) -> None:
        await outreach.on_approval_decided(
            approval.user_id,
            approval.id,
            approval.action,
            approved=approval.status is ApprovalStatus.APPROVED,
        )

    governance.decision_listeners.append(_outreach_decided)

    async def _revoke_gmail(user_id: UUID) -> None:
        await mail.disconnect(user_id)

    account = AccountService(
        tx=db.transaction,
        reader=lambda tx: SqlDataReader(_session(tx)),
        purger=lambda tx: SqlPurger(_session(tx)),
        audit=lambda tx: SqlAuditLog(_session(tx)),
        files=storage,
        closer=auth,
        integration_source=_Integrations(
            settings, auth, extraction, mail, scanned=bool(settings.clamav_host)
        ),
        before_delete=[_revoke_gmail],
    )
    return Container(
        settings=settings,
        db=db,
        auth=auth,
        governance=governance,
        knowledge=knowledge,
        documents=documents,
        extraction=extraction,
        jobs=jobs,
        matching=matching,
        builder=builder,
        tracking=tracking,
        account=account,
        mail=mail,
        outreach=outreach,
        workflows=workflows,
        queue_app=queue_app,
        checkpoint_pool=checkpoint_pool,
        engine=engine,
        http=http,
        public_http=public_http,
    )
