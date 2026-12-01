"""Live events for SSE (ADR-017): Postgres LISTEN/NOTIFY behind the `EventBus` interface.

Publish inside the transaction that makes the change; Postgres delivers the notification
only if it commits:

    async with db.unit_of_work(ctx) as session:
        ...  # the change
        await bus.publish(session, org_id, f"run:{run_id}", "completed", {"verdict": "pass"})

Event data travels through Postgres and the API process unfiltered: IDs, enums and
template text only, never PHI. Details stay behind the authorized GET endpoints.
Subscribers only get events for their own org and topic.
"""

import asyncio
import json
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from typing import Any, Protocol

import psycopg
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette import EventSourceResponse

from app.identity.domain import Principal

log = structlog.get_logger()

CHANNEL = "app_events"
MAX_PAYLOAD_BYTES = 7900  # pg_notify refuses payloads of 8000 bytes or more
MAX_STREAM_SECONDS = 600  # role/status changes reach an open stream within this time
_NOTIFY = text(f"SELECT pg_notify('{CHANNEL}', :payload)")


@dataclass(frozen=True)
class Event:
    name: str
    data: dict[str, Any]


class EventBus(Protocol):
    async def publish(
        self, session: AsyncSession, org_id: uuid.UUID, topic: str, event: str,
        data: dict[str, Any],
    ) -> None:  # fmt: skip
        """Send `event` to `topic` subscribers of `org_id` if the session's transaction
        commits. Raises ValueError if the payload is too large."""

    def subscribe(
        self, org_id: uuid.UUID, topic: str
    ) -> AbstractAsyncContextManager[AsyncIterator[Event]]:
        """Events published to `org_id` + `topic` from now on, until the block exits."""


class PgEventBus:
    """One LISTEN connection per process, opened on the first subscribe; events are
    handed to each subscriber's bounded queue. A slow subscriber loses events (WARNING);
    a lost connection reconnects with backoff. The UI polls as a fallback either way."""

    def __init__(self, conninfo: str, *, queue_size: int = 100) -> None:
        self._conninfo = conninfo
        self._queue_size = queue_size
        self._subscribers: dict[tuple[str, str], set[asyncio.Queue[Event]]] = defaultdict(set)
        self._listener: asyncio.Task[None] | None = None
        self.ready = asyncio.Event()  # set while LISTEN is active

    async def publish(
        self, session: AsyncSession, org_id: uuid.UUID, topic: str, event: str,
        data: dict[str, Any],
    ) -> None:  # fmt: skip
        payload = json.dumps({"org_id": str(org_id), "topic": topic, "event": event, "data": data})
        if len(payload.encode()) > MAX_PAYLOAD_BYTES:
            raise ValueError(f"event {event} is too large; send IDs and let clients fetch")
        await session.execute(_NOTIFY, {"payload": payload})

    @asynccontextmanager
    async def subscribe(self, org_id: uuid.UUID, topic: str) -> AsyncIterator[AsyncIterator[Event]]:
        if self._listener is None:
            self._listener = asyncio.create_task(self._listen())
        queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=self._queue_size)
        key = (str(org_id), topic)
        self._subscribers[key].add(queue)
        try:
            # Wait briefly for LISTEN so an event right after subscribing is not missed.
            with suppress(TimeoutError):
                await asyncio.wait_for(self.ready.wait(), timeout=5)
            yield _drain(queue)
        finally:
            self._subscribers[key].discard(queue)
            if not self._subscribers[key]:
                del self._subscribers[key]

    async def close(self) -> None:
        if self._listener is not None:
            self._listener.cancel()
            with suppress(asyncio.CancelledError):
                await self._listener
            self._listener = None

    async def _listen(self) -> None:
        delay = 1.0
        while True:
            try:
                async with await psycopg.AsyncConnection.connect(
                    self._conninfo, autocommit=True
                ) as conn:
                    await conn.execute(f"LISTEN {CHANNEL}")
                    self.ready.set()
                    delay = 1.0
                    async for note in conn.notifies():
                        self._deliver(note.payload)
            except Exception:
                log.exception("events.listener_failed")
            self.ready.clear()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    def _deliver(self, payload: str) -> None:
        message = json.loads(payload)
        event = Event(message["event"], message["data"])
        for queue in self._subscribers.get((message["org_id"], message["topic"]), ()):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                log.warning("events.dropped", action=event.name)


async def _drain(queue: asyncio.Queue[Event]) -> AsyncIterator[Event]:
    while True:
        yield await queue.get()


def sse_response(
    bus: EventBus, principal: Principal, topic: str, *, until: frozenset[str],
    max_seconds: float = MAX_STREAM_SECONDS,
) -> EventSourceResponse:  # fmt: skip
    """Stream `topic` events of the caller's org; end after an event named in `until`, or
    after `max_seconds`.

    The route must authorize access to the topic's record first (404 if not visible).
    An open stream never re-checks the user's role or status, so it is closed after
    `max_seconds`; the browser's EventSource reconnects through normal auth.
    """

    async def stream() -> AsyncIterator[dict[str, str]]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_seconds
        async with bus.subscribe(principal.org_id, topic) as events:
            while True:
                try:
                    event = await asyncio.wait_for(anext(events), deadline - loop.time())
                except TimeoutError:
                    return
                yield {"event": event.name, "data": json.dumps(event.data)}
                if event.name in until:
                    return

    return EventSourceResponse(stream(), ping=15)
