"""LangGraph checkpointer inside the RLS boundary (ADR-027, migration 0006).

The checkpointer runs on the scoped session's own connection, so every read and write
is part of the caller's transaction and filtered by RLS; the tables stamp `org_id` from
the session. Never build one on a separate connection or pool.

    async with db.unit_of_work(principal.rls()) as session:
        graph = builder.compile(checkpointer=await checkpointer(session))
        await graph.ainvoke(state, {"configurable": {"thread_id": chat_thread_id(...)}})

Thread IDs: chat threads are `chat:<user_id>:<session_id>` (RLS lets only that user see
them); other threads are `<kind>:<id>`, e.g. `verification:<run_id>`.
"""

import uuid

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection
from sqlalchemy.ext.asyncio import AsyncSession


def chat_thread_id(user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    return f"chat:{user_id}:{session_id}"


def thread_id(kind: str, record_id: uuid.UUID) -> str:
    """Non-chat thread, e.g. thread_id("verification", run_id)."""
    if kind == "chat":
        raise ValueError("use chat_thread_id() for chat threads")
    return f"{kind}:{record_id}"


async def checkpointer(session: AsyncSession) -> AsyncPostgresSaver:
    """A checkpointer bound to the session's transaction (RLS values already set)."""
    connection = await session.connection()
    raw = await connection.get_raw_connection()
    driver = raw.driver_connection  # psycopg's own connection, under SQLAlchemy
    if not isinstance(driver, AsyncConnection):
        raise TypeError("the checkpointer needs the psycopg async driver")
    return AsyncPostgresSaver(driver)
