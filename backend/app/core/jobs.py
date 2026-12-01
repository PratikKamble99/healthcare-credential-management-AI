"""Background jobs (ADR-010): Procrastinate behind the `JobQueue` interface.

Feature modules register jobs on `job_app`:

    @job_app.task(name="verification.run", pass_context=True, retry=RETRY)
    async def run_verification(context: JobContext, org_id: str, run_id: str) -> None:
        db: Database = context.additional_context["db"]
        async with db.unit_of_work(RlsContext(uuid.UUID(org_id), "system")) as session:
            ...

Jobs are queued only through the outbox (`core/outbox`), which adds `org_id`. Arguments
are IDs only. Jobs may run more than once (retries), so they must be idempotent.
"""

from typing import Any, Protocol

import procrastinate
from procrastinate.jobs import Job
from sqlalchemy.ext.asyncio import AsyncSession


class JobQueue(Protocol):
    async def enqueue(self, session: AsyncSession, job: str, args: dict[str, Any]) -> None:
        """Queue `job` in the session's transaction: it exists only if that commits.
        Raises for an unknown job name."""


class _Retry(procrastinate.BaseRetryStrategy):
    """Exponential backoff (2, 4, 8... s). A job runs at most `max_attempts` times, then
    Procrastinate marks it `failed` (our "dead") and logs an ERROR."""

    max_attempts = 5  # set from JOB_MAX_ATTEMPTS when the worker starts

    def get_retry_decision(
        self, *, exception: BaseException, job: Job
    ) -> procrastinate.RetryDecision | None:
        if job.attempts + 1 >= self.max_attempts:  # attempts = earlier runs
            return None
        return procrastinate.RetryDecision(retry_in={"seconds": 2 ** (job.attempts + 1)})


RETRY = _Retry()

# No connection settings here: queueing uses the caller's connection, and the worker
# swaps in a real connector (app/worker.py).
job_app = procrastinate.App(connector=procrastinate.PsycopgConnector())


class ProcrastinateQueue:
    async def enqueue(self, session: AsyncSession, job: str, args: dict[str, Any]) -> None:
        connection = await session.connection()
        raw = await connection.get_raw_connection()
        deferrer = job_app.configure_task(
            job, allow_unknown=False, connection=raw.driver_connection
        )
        await deferrer.defer_async(**args)
