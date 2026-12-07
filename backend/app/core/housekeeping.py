"""Hourly cleanup so the job, outbox, idempotency and checkpoint tables stay small
[T1.24, T1.26].

Scheduled by Procrastinate itself (a periodic task the worker defers), not through the
outbox: it belongs to no org and has no arguments.

ponytail: retention periods are constants until compliance agrees on values (T10.3).
"""

import procrastinate
import structlog
from procrastinate.manager import JobManager
from sqlalchemy import text

from app.core.checkpoint import checkpointer
from app.core.db import Database, RlsContext
from app.core.jobs import RETRY, job_app

log = structlog.get_logger()

JOB_RETENTION_HOURS = 7 * 24  # succeeded, cancelled, aborted; failed (dead) jobs are kept
OUTBOX_RETENTION_HOURS = 7 * 24  # sent rows only; unsent and given-up rows are kept
CHECKPOINT_IDLE_HOURS = 24  # then a thread keeps only its latest state; none is deleted

_ORG_IDS = text("SELECT housekeeping_org_ids()")
# RLS limits both to the org; the policies also limit them to sent rows / keys > 24 h old.
_SENT_OUTBOX = text(
    "DELETE FROM outbox WHERE dispatched_at < now() - make_interval(hours => :hours)"
)
_EXPIRED_KEYS = text("DELETE FROM idempotency_keys")
# Deciding already refuses an overdue item; this only makes its status say so.
_EXPIRED_APPROVALS = text(
    "UPDATE approvals SET status = 'expired' WHERE status = 'pending' AND expires_at <= now()"
)
# Idle threads with more than one checkpoint per namespace (= history left to trim).
# ponytail: no batch limit; add one if a run ever trims too many threads at once.
_IDLE_THREADS = text(
    "SELECT thread_id FROM checkpoints GROUP BY thread_id"
    " HAVING count(*) > count(DISTINCT checkpoint_ns)"
    " AND max((checkpoint ->> 'ts')::timestamptz) < now() - make_interval(hours => :hours)"
)


async def purge(db: Database, jobs: JobManager) -> None:
    await jobs.delete_old_jobs(
        nb_hours=JOB_RETENTION_HOURS, include_cancelled=True, include_aborted=True
    )
    async with db.engine.connect() as conn:  # no RLS values: only the function returns data
        org_ids = list((await conn.execute(_ORG_IDS)).scalars())
    outbox = keys = approvals = threads = 0
    for org_id in org_ids:
        system = RlsContext(org_id, "system")
        async with db.unit_of_work(system) as session:
            hours = {"hours": OUTBOX_RETENTION_HOURS}
            outbox += (await session.execute(_SENT_OUTBOX, hours)).rowcount  # type: ignore[attr-defined]
            keys += (await session.execute(_EXPIRED_KEYS)).rowcount  # type: ignore[attr-defined]
            approvals += (await session.execute(_EXPIRED_APPROVALS)).rowcount  # type: ignore[attr-defined]
            idle = await session.execute(_IDLE_THREADS, {"hours": CHECKPOINT_IDLE_HOURS})
            idle_ids = list(idle.scalars())
        for thread_id in idle_ids:  # one transaction each: a failure loses one thread only
            await _trim_thread(db, system, thread_id)
        threads += len(idle_ids)
    log.info(
        "housekeeping.done", org_count=len(org_ids), outbox_count=outbox, key_count=keys,
        approval_count=approvals, thread_count=threads,
    )  # fmt: skip


async def _trim_thread(db: Database, system: RlsContext, thread_id: str) -> None:
    async with db.unit_of_work(system) as session:
        # The library's keep_latest asks for REPEATABLE READ; Postgres accepts that inside
        # our transaction only if the transaction already runs at that level.
        await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        await (await checkpointer(session)).aprune([thread_id], strategy="keep_latest")


@job_app.periodic(cron="17 * * * *")
@job_app.task(name="core.housekeeping", pass_context=True, retry=RETRY)
async def housekeeping(context: procrastinate.JobContext, timestamp: int) -> None:
    await purge(context.additional_context["db"], context.app.job_manager)
