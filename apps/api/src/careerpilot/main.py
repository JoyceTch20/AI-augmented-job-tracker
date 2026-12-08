"""FastAPI application factory. Run with: uvicorn careerpilot.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from careerpilot.account.api.router import router as account_router
from careerpilot.bootstrap import Container, build_container
from careerpilot.builder.api.router import router as builder_router
from careerpilot.documents.api.router import router as documents_router
from careerpilot.extraction.api.router import router as extraction_router
from careerpilot.governance.api.router import router as governance_router
from careerpilot.identity.api.authenticator import SessionAuthenticator
from careerpilot.identity.api.router import router as identity_router
from careerpilot.jobs.api.router import router as jobs_router
from careerpilot.knowledge.api.router import router as knowledge_router
from careerpilot.mail.api.router import router as mail_router
from careerpilot.matching.api.router import router as matching_router
from careerpilot.orchestration.api.router import router as orchestration_router
from careerpilot.outreach.api.router import router as outreach_router
from careerpilot.settings import Settings, get_settings
from careerpilot.shared.api.health import router as health_router
from careerpilot.shared.api.middleware import RequestContextMiddleware
from careerpilot.shared.api.problems import register_problem_handlers
from careerpilot.shared.logging import configure_logging
from careerpilot.tracking.api.router import router as tracking_router

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None, container: Container | None = None) -> FastAPI:
    """`container` is injected by tests; they also manage its start/stop themselves."""
    settings = settings or (container.settings if container else get_settings())
    configure_logging(settings.log_level, json=settings.log_json)
    owns_container = container is None
    container = container or build_container(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if owns_container:
            await container.start()
        yield
        if owns_container:
            await container.stop()

    expose_docs = settings.env != "prod"
    app = FastAPI(
        title="CareerPilot API",
        version="0.0.1",
        lifespan=lifespan,
        openapi_url=f"{API_PREFIX}/openapi.json" if expose_docs else None,
        docs_url="/api/docs" if expose_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.container = container
    app.state.db = container.db
    app.state.auth_service = container.auth
    app.state.governance = container.governance
    app.state.workflows = container.workflows
    app.state.knowledge = container.knowledge
    app.state.documents = container.documents
    app.state.extraction = container.extraction
    app.state.jobs = container.jobs
    app.state.matching = container.matching
    app.state.builder = container.builder
    app.state.tracking = container.tracking
    app.state.account = container.account
    app.state.mail = container.mail
    app.state.outreach = container.outreach
    app.state.authenticator = SessionAuthenticator(container.auth)

    register_problem_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    for router in (
        health_router,
        identity_router,
        governance_router,
        orchestration_router,
        knowledge_router,
        documents_router,
        extraction_router,
        jobs_router,
        matching_router,
        builder_router,
        tracking_router,
        account_router,
        mail_router,
        outreach_router,
    ):
        app.include_router(router, prefix=API_PREFIX)
    return app
