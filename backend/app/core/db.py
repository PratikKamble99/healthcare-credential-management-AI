"""Async database access with row-level-security context (DATABASE.md §4, §5).

Every transaction gets four transaction-local settings that the RLS policies read
(through the `rls_*()` SQL functions): `app.org_id`, `app.role`, `app.user_id`,
`app.employee_id`. A session without an `RlsContext` cannot
start a transaction at all, and a login that could bypass RLS is refused.

Use:
    async with db.unit_of_work(ctx) as session:
        ...  # repositories use `session`; never commit inside them
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Literal

import structlog
from sqlalchemy import event, text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import Session, SessionTransaction

from app.core.config import Settings

log = structlog.get_logger()

DbRole = Literal["hr", "nurse", "compliance_officer", "admin", "system"]

_SET_RLS = text(
    "SELECT set_config('app.org_id', :org_id, true),"
    " set_config('app.role', :role, true),"
    " set_config('app.user_id', :user_id, true),"
    " set_config('app.employee_id', :employee_id, true)"
)
# Unsafe: superuser or BYPASSRLS (skip RLS), or owns tables (the migration login).
_CHECK_LOGIN = """
SELECT r.rolsuper OR r.rolbypassrls OR EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
    WHERE c.relowner = r.oid AND c.relnamespace = 'public'::regnamespace
)
FROM pg_catalog.pg_roles r WHERE r.rolname = current_user
"""


class RlsContextMissingError(RuntimeError):
    """A transaction tried to start without RLS values. Always a bug; never caught."""


class UnsafeDatabaseLoginError(RuntimeError):
    """The configured login could bypass RLS (superuser or BYPASSRLS)."""


@dataclass(frozen=True)
class RlsContext:
    """Who the transaction runs for. Built only by server code (from the Principal, or the
    job runner's system principal), never from request input."""

    org_id: uuid.UUID
    role: DbRole
    user_id: uuid.UUID | None = None  # None only for the system principal
    employee_id: uuid.UUID | None = None  # nurses only


class _RlsSession(Session):
    """Sync session behind AsyncSession; carries the RlsContext in `info`."""


@event.listens_for(_RlsSession, "after_begin")
def _apply_rls_context(
    session: Session, _transaction: SessionTransaction, connection: Connection
) -> None:
    # Runs for every transaction the session starts, including after a commit, so a
    # second transaction can never run without the values (set_config(..., true) is
    # transaction-local and resets on commit/rollback).
    ctx = session.info.get("rls")
    if not isinstance(ctx, RlsContext):
        log.critical("db.rls_context_missing")
        raise RlsContextMissingError("database transaction started without an RLS context")
    connection.execute(
        _SET_RLS,
        {
            "org_id": str(ctx.org_id),
            "role": ctx.role,
            "user_id": str(ctx.user_id) if ctx.user_id else "",
            "employee_id": str(ctx.employee_id) if ctx.employee_id else "",
        },
    )


def _refuse_unsafe_login(dbapi_connection: Any, _record: Any) -> None:
    # `Any`: SQLAlchemy passes the driver's connection adapter, which has no public type.
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute(_CHECK_LOGIN)
        row = cursor.fetchone()
    finally:
        cursor.close()
    if row is None or row[0]:
        log.critical("db.unsafe_login_refused")
        raise UnsafeDatabaseLoginError(
            "DATABASE_URL must use a login without SUPERUSER, BYPASSRLS or table ownership (app_rw)"
        )


def libpq_url(settings: Settings) -> str:
    """DATABASE_URL as a plain libpq URL, for direct psycopg users (job worker, events).
    Same login (app_rw) as the engine."""
    return (
        make_url(settings.database_url.get_secret_value())
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )


class Database:
    """Owns the engine and builds RLS-scoped units of work. One per process."""

    def __init__(self, settings: Settings) -> None:
        self.engine: AsyncEngine = create_async_engine(
            settings.database_url.get_secret_value(),
            pool_size=settings.database_pool_size,
            pool_pre_ping=True,
            connect_args={
                "options": f"-c statement_timeout={settings.database_statement_timeout_ms}"
            },
        )
        event.listen(self.engine.sync_engine, "connect", _refuse_unsafe_login)
        self._sessions = async_sessionmaker(
            self.engine, expire_on_commit=False, sync_session_class=_RlsSession
        )

    @asynccontextmanager
    async def unit_of_work(self, ctx: RlsContext) -> AsyncIterator[AsyncSession]:
        """One transaction for `ctx`: commits if the block succeeds, rolls back if it raises."""
        async with self._sessions(info={"rls": ctx}) as session, session.begin():
            yield session

    @asynccontextmanager
    async def identity_transaction(self) -> AsyncIterator[AsyncConnection]:
        """Sign-in only: a transaction with no RLS values, used before the user's org is
        known. Every table reads as empty here (fail closed); only the `auth_*` SECURITY
        DEFINER functions return data. Commits on success."""
        async with self.engine.begin() as connection:
            yield connection

    async def dispose(self) -> None:
        await self.engine.dispose()
