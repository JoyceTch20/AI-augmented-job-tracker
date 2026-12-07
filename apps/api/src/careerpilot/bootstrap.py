"""Composition root: the only place that wires concrete adapters to application services."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta

import httpx
import procrastinate
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool

from careerpilot.governance.application.services import GovernanceService
from careerpilot.governance.infrastructure.repositories import (
    SQL_GOVERNANCE_REPOS,
    NoCaps,
    NoIntegrations,
)
from careerpilot.identity.application.ports import OidcProvider
from careerpilot.identity.application.services import AuthService
from careerpilot.identity.domain.model import LockoutPolicy, SessionPolicy
from careerpilot.identity.infrastructure.google import GoogleOidcProvider
from careerpilot.identity.infrastructure.repositories import SQL_IDENTITY_REPOS, Argon2Hasher
from careerpilot.orchestration.application.services import WorkflowService
from careerpilot.orchestration.infrastructure.engine import LangGraphEngine
from careerpilot.orchestration.infrastructure.queue import (
    SERVICE_KEY,
    ProcrastinateQueue,
    build_queue_app,
)
from careerpilot.orchestration.infrastructure.repositories import SQL_ORCHESTRATION_REPOS
from careerpilot.orchestration.infrastructure.workflows.demo_approval import DemoApprovalWorkflow
from careerpilot.settings import Settings, google_redirect_uri
from careerpilot.shared.infrastructure.db import Database
from careerpilot.shared.infrastructure.pg import libpq_url


@dataclass(slots=True)
class Container:
    settings: Settings
    db: Database
    auth: AuthService
    governance: GovernanceService
    workflows: WorkflowService
    queue_app: procrastinate.App
    checkpoint_pool: AsyncConnectionPool[AsyncConnection[DictRow]]
    engine: LangGraphEngine
    http: httpx.AsyncClient = field(default_factory=httpx.AsyncClient)

    async def start(self) -> None:
        await self.checkpoint_pool.open()
        self.engine.use_checkpointer(AsyncPostgresSaver(self.checkpoint_pool))
        await self.queue_app.open_async()

    async def stop(self) -> None:
        await self.queue_app.close_async()
        await self.checkpoint_pool.close()
        await self.http.aclose()
        await self.db.dispose()

    async def run_worker(self, **options: object) -> None:
        """Process queued jobs (blocks unless wait=False)."""
        await self.queue_app.run_worker_async(
            additional_context={SERVICE_KEY: self.workflows},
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


def build_container(
    settings: Settings,
    *,
    queue_connector: procrastinate.BaseConnector | None = None,
    oidc_providers: Mapping[str, OidcProvider] | None = None,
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
    engine = LangGraphEngine({w.name: w for w in (DemoApprovalWorkflow(governance),)})
    workflows = WorkflowService(
        tx=db.transaction,
        repos=SQL_ORCHESTRATION_REPOS,
        queue=ProcrastinateQueue(queue_app),
        engine=engine,
    )
    governance.decision_listeners.append(workflows.on_approval_decided)
    return Container(
        settings=settings,
        db=db,
        auth=auth,
        governance=governance,
        workflows=workflows,
        queue_app=queue_app,
        checkpoint_pool=checkpoint_pool,
        engine=engine,
        http=http,
    )
