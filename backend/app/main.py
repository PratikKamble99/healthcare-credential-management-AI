"""API entry point. Run with:
    uvicorn --factory app.main:create_app --loop asyncio:SelectorEventLoop

`--loop asyncio:SelectorEventLoop`: async psycopg cannot run on Windows' default Proactor
loop. The selector loop is already the default on Linux, so it changes nothing there.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.approvals.router import router as approvals_router
from app.core.config import Settings, load_settings
from app.core.crypto import FieldCipher
from app.core.db import Database, libpq_url
from app.core.errors import install_error_handlers
from app.core.events import PgEventBus
from app.core.logging import configure_logging, request_logging
from app.core.tracing import configure_tracing
from app.credentials.router import router as credentials_router
from app.documents.checks import scanner_from_settings
from app.documents.router import previews as document_previews_router
from app.documents.router import router as documents_router
from app.documents.storage import storage_from_settings
from app.employees.router import directory_router, job_roles_router
from app.employees.router import router as employees_router
from app.identity.router import router as identity_router
from app.identity.tokens import TokenVerifier
from app.users.router import router as users_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the API. Settings load here, so bad configuration stops startup, not a request."""
    settings = settings or load_settings()
    configure_logging(settings.log_level)
    db = Database(settings)  # no connection is opened until the first unit of work
    cipher = FieldCipher.from_settings(settings)  # an unusable key stops startup here
    scanner = scanner_from_settings(settings)
    http = httpx.AsyncClient(timeout=5.0)  # identity provider calls (JWKS)
    events = PgEventBus(libpq_url(settings))  # listens only once someone subscribes
    tracing = configure_tracing(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        tracing.shutdown()  # flushes pending spans to the exporter
        await events.close()
        await http.aclose()
        await db.dispose()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.state.settings = settings
    app.state.db = db
    app.state.cipher = cipher
    app.state.storage = storage_from_settings(settings)
    app.state.scanner = scanner
    app.state.events = events
    app.state.tracer_provider = tracing
    app.state.tracer = tracing.get_tracer("app")
    app.state.token_verifier = TokenVerifier(settings, http)
    app.middleware("http")(request_logging)
    install_error_handlers(app)
    add_routes(app)
    return app


async def health() -> dict[str, str]:
    """Process is alive (DEPLOYMENT.md §2). Public; reveals nothing about configuration."""
    return {"status": "ok"}


def add_routes(app: FastAPI) -> None:
    """Every route; also used by `app.openapi_export`, which needs no settings."""
    app.get("/v1/health")(health)
    app.include_router(identity_router)
    app.include_router(users_router)
    app.include_router(employees_router)
    app.include_router(job_roles_router)
    app.include_router(directory_router)
    app.include_router(documents_router)
    app.include_router(document_previews_router)
    app.include_router(credentials_router)
    app.include_router(approvals_router)
