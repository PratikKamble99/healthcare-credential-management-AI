"""Transactional outbox (ADR-011): side effects are written with the change they follow and
sent after it commits.

    async with db.unit_of_work(principal.rls()) as session:
        ...  # the change
        await outbox.add(session, principal.org_id, "verification.run", {"run_id": run.id})

The dispatcher (worker process) moves each row into the job queue in the same transaction
that marks it dispatched, so a job is queued exactly once and never for a rolled-back change.
"""

import asyncio
import json
import uuid
from collections.abc import Mapping

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import Database, RlsContext
from app.core.jobs import JobQueue
from app.core.logging import mask_fields

log = structlog.get_logger()

BATCH_SIZE = 100

_INSERT = text(
    "INSERT INTO outbox (id, org_id, kind, payload)"
    " VALUES (:id, :org_id, :kind, CAST(:payload AS jsonb))"
)
_PENDING_ORGS = text("SELECT outbox_pending_orgs(:max_attempts)")
_PENDING = text(
    "SELECT id, kind, payload, attempts FROM outbox"
    " WHERE dispatched_at IS NULL AND attempts < :max_attempts"
    " ORDER BY created_at LIMIT :limit FOR UPDATE SKIP LOCKED"
)
_DISPATCHED = text("UPDATE outbox SET dispatched_at = now() WHERE id = :id")
_FAILED = text("UPDATE outbox SET attempts = attempts + 1, last_error = :error WHERE id = :id")


async def add(
    session: AsyncSession, org_id: uuid.UUID, kind: str, payload: Mapping[str, object]
) -> None:
    """Write one outbox row in the session's transaction.

    `payload` holds IDs only (keys ending in `_id`, `_ids`, `_count`...): anything the
    log masker would hide is refused, so no PHI reaches the queue.
    """
    clean = mask_fields(payload)
    if json.dumps(clean) != json.dumps(dict(payload), default=str):
        raise ValueError(f"outbox payload for {kind} may hold IDs and counts only")
    await session.execute(
        _INSERT,
        {"id": uuid.uuid4(), "org_id": org_id, "kind": kind, "payload": json.dumps(clean)},
    )


async def dispatch_pending(db: Database, queue: JobQueue, *, max_attempts: int) -> int:
    """Queue one batch of pending rows per org. Returns how many were queued."""
    async with db.engine.connect() as conn:  # no RLS values: only the function returns data
        result = await conn.execute(_PENDING_ORGS, {"max_attempts": max_attempts})
        org_ids = list(result.scalars())
    queued = 0
    for org_id in org_ids:
        async with db.unit_of_work(RlsContext(org_id, "system")) as session:
            rows = await session.execute(
                _PENDING, {"max_attempts": max_attempts, "limit": BATCH_SIZE}
            )
            for row in rows.all():
                try:
                    async with session.begin_nested():
                        await queue.enqueue(
                            session, row.kind, {**row.payload, "org_id": str(org_id)}
                        )
                        await session.execute(_DISPATCHED, {"id": row.id})
                    queued += 1
                except Exception as exc:  # recorded on the row and retried next tick
                    error = type(exc).__name__
                    await session.execute(_FAILED, {"id": row.id, "error": error})
                    gave_up = row.attempts + 1 >= max_attempts
                    (log.error if gave_up else log.warning)(
                        "outbox.gave_up" if gave_up else "outbox.dispatch_retry",
                        outbox_id=row.id,
                        action=row.kind,
                        error_type=error,
                    )
    return queued


async def run_dispatcher(
    db: Database, queue: JobQueue, *, interval_ms: int, max_attempts: int
) -> None:
    """Worker loop. A failed tick (e.g. database down) is logged and retried."""
    while True:
        try:
            await dispatch_pending(db, queue, max_attempts=max_attempts)
        except Exception:
            log.exception("outbox.dispatch_failed")
        await asyncio.sleep(interval_ms / 1000)
