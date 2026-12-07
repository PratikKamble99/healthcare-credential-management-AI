"""Housekeeping job [T1.24]: what it deletes and what it keeps, on real Postgres."""

import operator
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, TypedDict

import procrastinate
import psycopg
import pytest
import pytest_asyncio
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from testcontainers.community.postgres import PostgresContainer

from app.core.checkpoint import checkpointer, thread_id
from app.core.config import Settings
from app.core.db import Database, RlsContext
from app.core.housekeeping import housekeeping, purge
from app.core.jobs import job_app
from tests.integration.pg import APP_LOGIN, url_for

pytestmark = pytest.mark.asyncio

ORG_A, ORG_B = (uuid.UUID(f"00000000-0000-7000-8000-{0x400000 + n:012x}") for n in (1, 2))
USER = uuid.UUID("00000000-0000-7000-8000-000000400009")
OLD, RECENT = "8 days", "1 hour"


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        for org in (ORG_A, ORG_B):
            conn.execute(
                "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Hk Org', 'UTC')",
                (org,),
            )
            for kind, sent_ago, created_ago in [
                ("hk-sent-old", OLD, OLD),
                ("hk-sent-recent", RECENT, OLD),
                ("hk-unsent-old", None, OLD),  # pending or given up: never deleted
            ]:
                conn.execute(
                    "INSERT INTO outbox (id, org_id, kind, payload, created_at, dispatched_at)"
                    " VALUES (gen_random_uuid(), %s, %s, '{}', now() - %s::interval,"
                    " now() - %s::interval)",
                    (org, kind, created_ago, sent_ago),
                )
            for key, ago in [("hk-key-old", "25 hours"), ("hk-key-live", RECENT)]:
                conn.execute(
                    "INSERT INTO idempotency_keys (org_id, user_id, key, endpoint,"
                    " request_hash, created_at) VALUES (%s, %s, %s, 'e', 'h',"
                    " now() - %s::interval)",
                    (org, USER, key, ago),
                )
            for step, status, expires_in in [
                ("hk-appr-overdue", "pending", "-1 minute"),
                ("hk-appr-future", "pending", "1 day"),
                ("hk-appr-no-expiry", "pending", None),
                ("hk-appr-cancelled", "cancelled", "-1 day"),
            ]:
                conn.execute(
                    "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
                    " allowed_actions, status, expires_at) VALUES (gen_random_uuid(), %s, %s,"
                    " 'low_confidence', %s, 'hr', '{approve}', %s, now() + %s::interval)",
                    (org, f"hk:{org}", step, status, expires_in),
                )
        for task, status, ago in [
            ("hk.succeeded_old", "succeeded", OLD),
            ("hk.cancelled_old", "cancelled", OLD),
            ("hk.aborted_old", "aborted", OLD),
            ("hk.failed_old", "failed", OLD),  # dead jobs are kept for investigation
            ("hk.succeeded_recent", "succeeded", RECENT),
            ("hk.todo_old", "todo", OLD),
        ]:
            [(job_id,)] = conn.execute(
                "INSERT INTO procrastinate_jobs (queue_name, task_name, status)"
                " VALUES ('default', %s, %s) RETURNING id",
                (task, status),
            ).fetchall()
            conn.execute("DELETE FROM procrastinate_events WHERE job_id = %s", (job_id,))
            conn.execute(
                "INSERT INTO procrastinate_events (job_id, type, at)"
                " VALUES (%s, 'deferred', now() - %s::interval)",
                (job_id, ago),
            )
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


def names(container: PostgresContainer, sql: str, *args: object) -> set[str]:
    with psycopg.connect(container.get_connection_url()) as conn:
        return {row[0] for row in conn.execute(sql, args).fetchall()}


async def run_purge(db: Database, container: PostgresContainer) -> None:
    conninfo = url_for(container, APP_LOGIN).replace("postgresql+psycopg", "postgresql")
    with job_app.replace_connector(procrastinate.PsycopgConnector(conninfo=conninfo)):
        async with job_app.open_async():
            await purge(db, job_app.job_manager)


async def test_purge_deletes_only_what_is_past_retention(
    db: Database, seeded: PostgresContainer
) -> None:
    await run_purge(db, seeded)

    for org in (ORG_A, ORG_B):
        assert names(seeded, "SELECT kind FROM outbox WHERE org_id = %s", org) == {
            "hk-sent-recent", "hk-unsent-old",
        }  # fmt: skip
        assert names(seeded, "SELECT key FROM idempotency_keys WHERE org_id = %s", org) == {
            "hk-key-live"
        }
        expired = "SELECT step FROM approvals WHERE org_id = %s AND status = 'expired'"
        assert names(seeded, expired, org) == {"hk-appr-overdue"}  # decided items untouched
    jobs = "SELECT task_name FROM procrastinate_jobs WHERE task_name LIKE 'hk.%%'"
    assert names(seeded, jobs) == {"hk.failed_old", "hk.succeeded_recent", "hk.todo_old"}


class State(TypedDict):
    steps: Annotated[list[str], operator.add]


def paused_graph() -> StateGraph[State]:
    def review(state: State) -> dict[str, list[str]]:
        return {"steps": [f"reviewed:{interrupt('needs a human')}"]}

    graph = StateGraph(State)
    graph.add_node("start", lambda state: {"steps": ["started"]})
    graph.add_node("review", review)
    graph.add_edge(START, "start")
    graph.add_edge("start", "review")
    graph.add_edge("review", END)
    return graph


def checkpoint_count(container: PostgresContainer, thread: str) -> int:
    with psycopg.connect(container.get_connection_url()) as conn:
        [(count,)] = conn.execute(
            "SELECT count(*) FROM checkpoints WHERE thread_id = %s", (thread,)
        ).fetchall()
    return int(count)


async def test_idle_threads_keep_only_their_latest_state(
    db: Database, seeded: PostgresContainer
) -> None:
    system = RlsContext(ORG_A, "system")
    idle, active = (thread_id("verification", uuid.uuid4()) for _ in range(2))
    for thread in (idle, active):  # each pauses for a human with several checkpoints
        async with db.unit_of_work(system) as session:
            graph = paused_graph().compile(checkpointer=await checkpointer(session))
            await graph.ainvoke({"steps": []}, {"configurable": {"thread_id": thread}})
    with psycopg.connect(seeded.get_connection_url()) as conn:
        conn.execute(
            "UPDATE checkpoints SET checkpoint = jsonb_set(checkpoint, '{ts}',"
            " to_jsonb((now() - interval '2 days')::text)) WHERE thread_id = %s",
            (idle,),
        )
    before = checkpoint_count(seeded, active)
    assert checkpoint_count(seeded, idle) == before > 1

    await run_purge(db, seeded)

    assert (checkpoint_count(seeded, idle), checkpoint_count(seeded, active)) == (1, before)
    async with db.unit_of_work(RlsContext(ORG_A, "hr", user_id=USER)) as session:
        graph = paused_graph().compile(checkpointer=await checkpointer(session))
        resumed = await graph.ainvoke(
            Command(resume="approve"), {"configurable": {"thread_id": idle}}
        )
    assert resumed["steps"] == ["started", "reviewed:approve"]  # still resumes


async def test_housekeeping_is_scheduled_hourly() -> None:
    [periodic] = [
        p for p in job_app.periodic_registry.periodic_tasks.values() if p.task is housekeeping
    ]
    assert periodic.cron == "17 * * * *"
