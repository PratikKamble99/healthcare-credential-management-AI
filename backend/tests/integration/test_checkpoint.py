"""LangGraph checkpointer inside the RLS boundary (ADR-027) on real Postgres."""

import importlib
import operator
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any, TypedDict

import psycopg
import pytest
import pytest_asyncio
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.postgres.base import BasePostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from app.core.checkpoint import chat_thread_id, checkpointer, thread_id
from app.core.config import Settings
from app.core.db import Database, RlsContext
from tests.integration.pg import MIGRATOR_LOGIN, url_for

pytestmark = pytest.mark.asyncio

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
HR, NURSE, CO, ADMIN = (uuid.uuid4() for _ in range(4))
EMPLOYEE = uuid.uuid4()
CALLERS: dict[str, RlsContext] = {
    "hr": RlsContext(ORG, "hr", user_id=HR),
    "nurse": RlsContext(ORG, "nurse", user_id=NURSE, employee_id=EMPLOYEE),
    "compliance_officer": RlsContext(ORG, "compliance_officer", user_id=CO),
    "admin": RlsContext(ORG, "admin", user_id=ADMIN),
    "system": RlsContext(ORG, "system"),
    "other_org_system": RlsContext(OTHER_ORG, "system"),
}
VERIFICATION = thread_id("verification", uuid.uuid4())
HR_CHAT = chat_thread_id(HR, uuid.uuid4())
NURSE_CHAT = chat_thread_id(NURSE, uuid.uuid4())


class State(TypedDict):
    steps: Annotated[list[str], operator.add]


def build_graph() -> StateGraph[State]:
    def start(state: State) -> dict[str, list[str]]:
        return {"steps": ["started"]}

    def review(state: State) -> dict[str, list[str]]:
        decision = interrupt("needs a human")  # pauses; the checkpoint holds the state
        return {"steps": [f"reviewed:{decision}"]}

    graph = StateGraph(State)
    graph.add_node("start", start)
    graph.add_node("review", review)
    graph.add_edge(START, "start")
    graph.add_edge("start", "review")
    graph.add_edge("review", END)
    return graph


def config(thread: str) -> Any:
    return {"configurable": {"thread_id": thread}}


@pytest_asyncio.fixture
async def db(db_settings: Settings, migrated: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


async def compiled(session: Any) -> CompiledStateGraph[State]:
    return build_graph().compile(checkpointer=await checkpointer(session))


async def start_thread(db: Database, ctx: RlsContext, thread: str) -> None:
    async with db.unit_of_work(ctx) as session:
        await (await compiled(session)).ainvoke({"steps": []}, config(thread))


async def visible_threads(db: Database, ctx: RlsContext) -> set[str]:
    async with db.unit_of_work(ctx) as session:
        result = await session.execute(text("SELECT DISTINCT thread_id FROM checkpoints"))
        return set(result.scalars())


async def test_graph_pauses_and_resumes_through_the_scoped_checkpointer(
    db: Database, migrated: PostgresContainer
) -> None:
    thread = thread_id("verification", uuid.uuid4())
    await start_thread(db, CALLERS["system"], thread)

    async with db.unit_of_work(CALLERS["hr"]) as session:  # HR decides in a later request
        result = await (await compiled(session)).ainvoke(Command(resume="approve"), config(thread))

    assert result["steps"] == ["started", "reviewed:approve"]
    with psycopg.connect(migrated.get_connection_url()) as conn:
        orgs = conn.execute(
            "SELECT DISTINCT org_id FROM checkpoints WHERE thread_id = %s"
            " UNION SELECT DISTINCT org_id FROM checkpoint_blobs WHERE thread_id = %s"
            " UNION SELECT DISTINCT org_id FROM checkpoint_writes WHERE thread_id = %s",
            (thread, thread, thread),
        ).fetchall()
    assert orgs == [(ORG,)]  # stamped by the column default, unknown to the library


@pytest_asyncio.fixture
async def threads(db: Database) -> None:
    await start_thread(db, CALLERS["system"], VERIFICATION)
    await start_thread(db, CALLERS["hr"], HR_CHAT)
    await start_thread(db, CALLERS["nurse"], NURSE_CHAT)


EXPECTED = {
    "system": {VERIFICATION, HR_CHAT, NURSE_CHAT},
    "hr": {VERIFICATION, HR_CHAT},
    "compliance_officer": {VERIFICATION},
    "nurse": {NURSE_CHAT},
    "admin": set(),
    "other_org_system": set(),
}


@pytest.mark.parametrize("caller", list(EXPECTED))
async def test_each_role_sees_only_its_threads(db: Database, threads: None, caller: str) -> None:
    mine = {VERIFICATION, HR_CHAT, NURSE_CHAT}

    assert await visible_threads(db, CALLERS[caller]) & mine == EXPECTED[caller]


async def test_the_library_cannot_load_another_users_chat(db: Database, threads: None) -> None:
    async with db.unit_of_work(CALLERS["hr"]) as session:
        saver = await checkpointer(session)
        assert await saver.aget_tuple(config(HR_CHAT)) is not None
        assert await saver.aget_tuple(config(NURSE_CHAT)) is None


@pytest.mark.parametrize(
    ("caller", "thread"),
    [("hr", chat_thread_id(NURSE, uuid.uuid4())),
     ("nurse", thread_id("verification", uuid.uuid4())),
     ("admin", chat_thread_id(ADMIN, uuid.uuid4()))],
    ids=["someone-elses-chat", "nurse-verification", "admin-anything"],
)  # fmt: skip
async def test_writing_a_thread_outside_ones_scope_is_refused(
    db: Database, caller: str, thread: str
) -> None:
    # The library talks to psycopg directly, so the error is psycopg's own.
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
        await start_thread(db, CALLERS[caller], thread)


async def test_without_rls_values_nothing_can_be_written(db: Database) -> None:
    async with db.engine.connect() as conn:  # app login, no RLS values
        with pytest.raises(DBAPIError, match="row-level security"):
            await conn.execute(
                text(
                    "INSERT INTO checkpoints (thread_id, checkpoint_id, checkpoint)"
                    " VALUES ('verification:x', '1', '{}')"
                )
            )


# --- Upgrade guard (ADR-027 consequence) ------------------------------------------------


def _normalized(statements: list[str]) -> list[str]:
    return [" ".join(sql.split()) for sql in statements]


async def test_installed_checkpointer_migrations_match_migration_0006() -> None:
    migration = importlib.import_module("migrations.versions.0006_checkpoints")

    # Fails after a langgraph-checkpoint-postgres upgrade that changes its schema: add a
    # migration applying the new statements, then re-check the RLS and org default.
    assert _normalized(BasePostgresSaver.MIGRATIONS) == _normalized(
        migration.CHECKPOINTER_MIGRATIONS
    )


async def test_library_setup_leaves_rls_and_the_org_default_in_place(
    migrated: PostgresContainer,
) -> None:
    conninfo = url_for(migrated, MIGRATOR_LOGIN).replace("postgresql+psycopg", "postgresql")
    async with AsyncPostgresSaver.from_conn_string(conninfo) as saver:
        await saver.setup()  # what someone might run by mistake; must change nothing

    with psycopg.connect(migrated.get_connection_url()) as conn:
        rows = conn.execute(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " pg_get_expr(d.adbin, d.adrelid)"
            " FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'org_id'"
            " JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum"
            " WHERE c.relname IN ('checkpoints', 'checkpoint_blobs', 'checkpoint_writes')"
            " ORDER BY c.relname"
        ).fetchall()
    assert rows == [
        (name, True, True, "rls_org_id()")
        for name in ("checkpoint_blobs", "checkpoint_writes", "checkpoints")
    ]
