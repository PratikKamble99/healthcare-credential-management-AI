"""Event bus on real Postgres LISTEN/NOTIFY."""

import asyncio
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import Database, RlsContext, libpq_url
from app.core.events import Event, PgEventBus

pytestmark = pytest.mark.asyncio

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()  # pg_notify needs no org rows
TOPIC = "run:test"


@pytest_asyncio.fixture
async def db(db_settings: Settings, migrated: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


@pytest_asyncio.fixture
async def bus(db_settings: Settings) -> AsyncIterator[PgEventBus]:
    events = PgEventBus(libpq_url(db_settings), queue_size=2)
    yield events
    await events.close()


async def publish(
    db: Database, bus: PgEventBus, org: uuid.UUID, topic: str, event: str, *, fail: bool = False
) -> None:
    async with db.unit_of_work(RlsContext(org, "system")) as session:
        await bus.publish(session, org, topic, event, {"step": event})
        if fail:
            raise RuntimeError("change rolled back")


async def next_event(events: AsyncIterator[Event]) -> Event:
    return await asyncio.wait_for(anext(events), timeout=5)


async def test_committed_event_reaches_the_subscriber(db: Database, bus: PgEventBus) -> None:
    async with bus.subscribe(ORG, TOPIC) as events:
        await publish(db, bus, ORG, TOPIC, "extracting")

        assert await next_event(events) == Event("extracting", {"step": "extracting"})


async def test_rolled_back_and_foreign_events_are_not_delivered(
    db: Database, bus: PgEventBus
) -> None:
    async with bus.subscribe(ORG, TOPIC) as events:
        with pytest.raises(RuntimeError, match="rolled back"):
            await publish(db, bus, ORG, TOPIC, "rolled_back", fail=True)
        await publish(db, bus, OTHER_ORG, TOPIC, "other_org")
        await publish(db, bus, ORG, "run:other", "other_topic")
        await publish(db, bus, ORG, TOPIC, "sentinel")

        assert (await next_event(events)).name == "sentinel"


async def test_slow_subscriber_loses_events_beyond_its_queue(db: Database, bus: PgEventBus) -> None:
    async with bus.subscribe(ORG, TOPIC) as events:
        for step in ("one", "two", "three"):
            await publish(db, bus, ORG, TOPIC, step)
        await asyncio.sleep(0.5)  # let the listener deliver all three

        assert [(await next_event(events)).name for _ in range(2)] == ["one", "two"]
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(events), timeout=0.5)


async def test_oversized_event_is_refused(db: Database, bus: PgEventBus) -> None:
    with pytest.raises(ValueError, match="too large"):
        async with db.unit_of_work(RlsContext(ORG, "system")) as session:
            await bus.publish(session, ORG, TOPIC, "big", {"summary": "x" * 8000})
