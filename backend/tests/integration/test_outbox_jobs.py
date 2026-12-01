"""Outbox, dispatcher and job queue on real Postgres with Procrastinate."""

import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import procrastinate
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer

from app.core import outbox
from app.core.config import Settings
from app.core.db import Database, RlsContext
from app.core.jobs import RETRY, ProcrastinateQueue, job_app
from app.core.logging import configure_logging
from tests.conftest import LogReader
from tests.integration.pg import APP_LOGIN, url_for

pytestmark = pytest.mark.asyncio


def uid(n: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-7000-8000-{0x300000 + n:012x}")


ORG_A, ORG_B, ORG_C, ORG_D = uid(0xA), uid(0xB), uid(0xC), uid(0xD)
HR_A = RlsContext(ORG_A, "hr", user_id=uid(1))

# What the test job saw: (org_id from args, org_id the RLS session was scoped to).
ran: list[tuple[str, str]] = []


@job_app.task(name="test.record_org", pass_context=True, retry=RETRY)
async def record_org(context: procrastinate.JobContext, org_id: str, run_id: str) -> None:
    db: Database = context.additional_context["db"]
    async with db.unit_of_work(RlsContext(uuid.UUID(org_id), "system")) as session:
        scoped = (await session.execute(text("SELECT rls_org_id()"))).scalar_one()
    ran.append((org_id, str(scoped)))


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        for org in (ORG_A, ORG_B, ORG_C, ORG_D):
            conn.execute(
                "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Jobs Org', 'UTC')",
                (org,),
            )
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


def query(container: PostgresContainer, sql: str, *args: object) -> list[tuple[Any, ...]]:
    with psycopg.connect(container.get_connection_url()) as conn:
        return conn.execute(sql, args).fetchall()


def outbox_rows(container: PostgresContainer, org: uuid.UUID) -> list[tuple[Any, ...]]:
    return query(
        container,
        "SELECT kind, payload, dispatched_at IS NOT NULL, attempts, last_error"
        " FROM outbox WHERE org_id = %s ORDER BY created_at",
        org,
    )


def jobs_for(container: PostgresContainer, org: uuid.UUID) -> list[tuple[Any, ...]]:
    return query(
        container,
        "SELECT task_name, args FROM procrastinate_jobs WHERE args->>'org_id' = %s",
        str(org),
    )


async def test_add_writes_in_the_callers_transaction(
    db: Database, seeded: PostgresContainer
) -> None:
    async def add_then_fail() -> None:
        async with db.unit_of_work(HR_A) as session:
            await outbox.add(session, ORG_A, "test.record_org", {"run_id": uid(0xF0)})
            raise ValueError("the change failed")

    with pytest.raises(ValueError, match="the change failed"):
        await add_then_fail()
    assert outbox_rows(seeded, ORG_A) == []

    async with db.unit_of_work(HR_A) as session:
        await outbox.add(session, ORG_A, "test.record_org", {"run_id": uid(0xF1)})
    assert outbox_rows(seeded, ORG_A) == [
        ("test.record_org", {"run_id": str(uid(0xF1))}, False, 0, None)
    ]


@pytest.mark.parametrize(
    "payload",
    [{"holder": "Test Person"}, {"note_id": "test.person@example.com"}, {"run": {"id": 1}}],
    ids=["unknown-field", "pii-in-id-field", "nested"],
)
async def test_add_refuses_anything_but_ids(
    db: Database, seeded: PostgresContainer, payload: dict[str, object]
) -> None:
    with pytest.raises(ValueError, match="IDs and counts only"):
        async with db.unit_of_work(HR_A) as session:
            await outbox.add(session, ORG_A, "test.record_org", payload)


async def test_dispatch_queues_each_row_once_for_its_org(
    db: Database, seeded: PostgresContainer
) -> None:
    for org in (ORG_B, ORG_C):
        async with db.unit_of_work(RlsContext(org, "nurse", user_id=uid(2))) as session:
            await outbox.add(session, org, "test.record_org", {"run_id": uid(0xF2)})

    await outbox.dispatch_pending(db, ProcrastinateQueue(), max_attempts=5)
    await outbox.dispatch_pending(db, ProcrastinateQueue(), max_attempts=5)  # nothing new

    for org in (ORG_B, ORG_C):
        assert jobs_for(seeded, org) == [
            ("test.record_org", {"run_id": str(uid(0xF2)), "org_id": str(org)})
        ]
        [(_, _, dispatched, attempts, error)] = outbox_rows(seeded, org)
        assert (dispatched, attempts, error) == (True, 0, None)


async def test_unknown_job_is_retried_then_given_up(
    db: Database, seeded: PostgresContainer, capture_logs: Callable[[], LogReader]
) -> None:
    configure_logging("INFO")
    logs = capture_logs()
    async with db.unit_of_work(RlsContext(ORG_D, "hr", user_id=uid(3))) as session:
        await outbox.add(session, ORG_D, "test.no_such_job", {"run_id": uid(0xF3)})

    for expected_attempts in (1, 2, 2):  # the third tick no longer picks it up
        await outbox.dispatch_pending(db, ProcrastinateQueue(), max_attempts=2)
        [(_, _, dispatched, attempts, error)] = outbox_rows(seeded, ORG_D)
        assert (dispatched, attempts, error) == (False, expected_attempts, "TaskNotFound")

    assert jobs_for(seeded, ORG_D) == []
    gave_up = [line for line in logs() if line["event"] == "outbox.gave_up"]
    assert [(line["level"], line["action"]) for line in gave_up] == [("error", "test.no_such_job")]


async def test_worker_runs_the_job_as_system_for_its_org(
    db: Database, seeded: PostgresContainer
) -> None:
    async with db.unit_of_work(HR_A) as session:
        await outbox.add(session, ORG_A, "test.record_org", {"run_id": uid(0xF4)})
    await outbox.dispatch_pending(db, ProcrastinateQueue(), max_attempts=5)

    conninfo = url_for(seeded, APP_LOGIN).replace("postgresql+psycopg", "postgresql")
    with job_app.replace_connector(procrastinate.PsycopgConnector(conninfo=conninfo)):
        async with job_app.open_async():
            await job_app.run_worker_async(
                wait=False, install_signal_handlers=False, listen_notify=False,
                additional_context={"db": db},
            )  # fmt: skip

    assert (str(ORG_A), str(ORG_A)) in ran
