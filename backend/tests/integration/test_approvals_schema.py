"""Migration 0015 rules beyond the RLS suite: integrity constraints (as superuser) and
how decisions are guarded (as the app login under RLS). Synthetic rows only."""

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import Database, RlsContext
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
HR, CO = uuid.uuid4(), uuid.uuid4()
RUN, OTHER_RUN = uuid.uuid4(), uuid.uuid4()
Conn = psycopg.Connection[Any]

INSERT = (
    "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
    " requested_for_user_id, run_id, allowed_actions, status, decided_by, decided_at)"
    " VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, %s, %s, '{approve}', %s, %s, %s)"
)


def row(**overrides: Any) -> tuple[Any, ...]:
    values = {"org": ORG, "thread": "verification:x", "kind": "low_confidence",
              "step": str(uuid.uuid4()), "role": "hr", "requester": None, "run": RUN,
              "status": "pending", "decided_by": None, "decided_at": None} | overrides  # fmt: skip
    return tuple(values.values())


@pytest.fixture(scope="module")
def conn(migrated: PostgresContainer) -> Iterator[Conn]:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        for org in (ORG, OTHER_ORG):
            conn.execute(
                "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'appr', 'UTC')",
                (org,),
            )
        for user, role in ((HR, "hr"), (CO, "compliance_officer")):
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
                " invite_expires_at) VALUES (%s, %s, %s, 'n', %s, 'invited', now(), now())",
                (user, ORG, f"u{user.hex}@example.com", role),
            )
        for run, org in ((RUN, ORG), (OTHER_RUN, OTHER_ORG)):
            employee, doc = uuid.uuid4(), uuid.uuid4()
            insert_employee(conn, employee, org)
            conn.execute(
                "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type,"
                " storage_key, sha256, mime_type, size_bytes)"
                " VALUES (%s, %s, %s, %s, 'license', 'k', 'h', 'application/pdf', 1)",
                (doc, org, employee, HR),
            )
            conn.execute(
                "INSERT INTO verification_runs (id, org_id, document_id, thread_id,"
                " graph_version) VALUES (%s, %s, %s, %s, 'v1')",
                (run, org, doc, f"verification:{run}"),
            )
        yield conn


def refused(conn: Conn, *params: Any) -> bool:
    try:
        conn.execute(INSERT, params)
    except (psycopg.errors.CheckViolation, psycopg.errors.ForeignKeyViolation,
            psycopg.errors.UniqueViolation):  # fmt: skip
        return True
    return False


def test_a_valid_row_is_accepted(conn: Conn) -> None:
    assert not refused(conn, *row())


@pytest.mark.parametrize(
    "overrides",
    [{"role": "admin"}, {"kind": "anything"}, {"status": "done"},
     {"kind": "chat_confirmation"},  # no requester
     {"status": "approved"},  # no decider
     {"run": OTHER_RUN}],  # another org's run
    ids=["admin-role", "bad-kind", "bad-status", "chat-without-requester",
         "decided-without-decider", "cross-org-run"],
)  # fmt: skip
def test_constraints(conn: Conn, overrides: dict[str, Any]) -> None:
    assert refused(conn, *row(**overrides))


def test_creation_is_idempotent_per_thread_kind_and_step(conn: Conn) -> None:
    assert not refused(conn, *row(step="same"))
    assert refused(conn, *row(step="same"))


# Decisions under RLS, as the app login.


@pytest_asyncio.fixture
async def db(
    db_settings: Settings, migrated: PostgresContainer, conn: Conn
) -> AsyncIterator[Database]:
    url = SecretStr(url_for(migrated, APP_LOGIN))
    database = Database(db_settings.model_copy(update={"database_url": url}))
    yield database
    await database.dispose()


def pending(conn: Conn, role: str = "hr") -> str:
    step = str(uuid.uuid4())
    conn.execute(INSERT, row(step=step, role=role))
    return step


async def decide(db: Database, user: uuid.UUID, role: str, step: str, set_: str) -> int | None:
    """Rows changed, or None if RLS refused the new row."""
    try:
        async with db.unit_of_work(RlsContext(ORG, role, user)) as session:  # type: ignore[arg-type]
            result = await session.execute(
                text(f"UPDATE approvals SET {set_} WHERE step = :step"),  # noqa: S608  # constants
                {"step": step, "me": user, "co": CO},
            )
            return int(result.rowcount)  # type: ignore[attr-defined]
    except DBAPIError as exc:
        if "row-level security" not in str(exc.orig):
            raise
        return None


APPROVE = "status = 'approved', decided_by = :me, decided_at = now()"


@pytest.mark.asyncio
async def test_first_decision_wins(db: Database, conn: Conn) -> None:
    step = pending(conn)

    assert await decide(db, HR, "hr", step, APPROVE) == 1
    assert await decide(db, HR, "hr", step, "status = 'rejected'") == 0  # already decided


@pytest.mark.asyncio
async def test_a_decision_cannot_name_someone_else(db: Database, conn: Conn) -> None:
    step = pending(conn)

    assert await decide(db, HR, "hr", step, APPROVE.replace(":me", ":co")) is None


@pytest.mark.asyncio
async def test_hr_can_neither_decide_nor_reassign_compliance_items(
    db: Database, conn: Conn
) -> None:
    assert await decide(db, HR, "hr", pending(conn, "compliance_officer"), APPROVE) == 0
    assert await decide(db, HR, "hr", pending(conn), "required_role = 'compliance_officer'") is None
