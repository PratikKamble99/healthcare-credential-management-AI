import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sse_starlette import EventSourceResponse

from app.core.events import Event, sse_response
from app.identity.domain import Principal

ORG = uuid.uuid4()
CALLER = Principal(user_id=uuid.uuid4(), org_id=ORG, role="hr", employee_id=None, request_id="r")


class FakeBus:
    """Replays fixed events for one org + topic; records what was subscribed."""

    def __init__(self, events: list[Event]) -> None:
        self.events = events
        self.subscribed: list[tuple[uuid.UUID, str]] = []

    async def publish(
        self, session: object, org_id: uuid.UUID, topic: str, event: str, data: dict[str, Any]
    ) -> None:
        raise NotImplementedError

    @asynccontextmanager
    async def subscribe(self, org_id: uuid.UUID, topic: str) -> AsyncIterator[AsyncIterator[Event]]:
        self.subscribed.append((org_id, topic))

        async def replay() -> AsyncIterator[Event]:
            for event in self.events:
                yield event
            await asyncio.Event().wait()  # then stay open, like a real stream

        yield replay()


def stream_body(bus: FakeBus, max_seconds: float = 600) -> str:
    app = FastAPI()

    @app.get("/events")
    async def events() -> EventSourceResponse:
        return sse_response(
            bus, CALLER, "run:1", until=frozenset({"completed"}), max_seconds=max_seconds
        )

    client = TestClient(app, backend_options={"loop_factory": asyncio.SelectorEventLoop})
    with client.stream("GET", "/events") as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        return response.read().decode()


def test_stream_sends_events_and_ends_after_a_terminal_one() -> None:
    bus = FakeBus(
        [
            Event("step", {"step": "extracting"}),
            Event("completed", {"verdict": "pass"}),
            Event("step", {"step": "never sent"}),
        ]
    )

    body = stream_body(bus)

    assert 'event: step\r\ndata: {"step": "extracting"}' in body
    assert 'event: completed\r\ndata: {"verdict": "pass"}' in body
    assert "never sent" not in body


def test_stream_closes_after_its_maximum_lifetime() -> None:
    # No terminal event ever comes: without the limit this stream would stay open forever.
    bus = FakeBus([Event("step", {"step": "extracting"})])

    body = stream_body(bus, max_seconds=0.2)

    assert 'event: step\r\ndata: {"step": "extracting"}' in body


def test_stream_subscribes_only_to_the_callers_org() -> None:
    bus = FakeBus([Event("completed", {})])

    stream_body(bus)

    assert bus.subscribed == [(ORG, "run:1")]
