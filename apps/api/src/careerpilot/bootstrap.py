"""Composition root: the only place that wires concrete adapters to application services."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import cast
from uuid import UUID

import httpx
import procrastinate
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.ext.asyncio import AsyncSession

from careerpilot.builder.application.ports import DocumentCompiler
from careerpilot.builder.application.services import BuilderService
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
from careerpilot.knowledge.infrastructure.repositories import SQL_KNOWLEDGE_REPOS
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
from careerpilot.settings import Settings, google_redirect_uri
from careerpilot.shared.application.transactions import Tx
from careerpilot.shared.infrastructure.db import Database, SqlTx
from careerpilot.shared.infrastructure.pg import libpq_url
from careerpilot.shared.logging import get_logger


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
        workflows=workflows,
        queue_app=queue_app,
        checkpoint_pool=checkpoint_pool,
        engine=engine,
        http=http,
        public_http=public_http,
    )
