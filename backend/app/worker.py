"""Worker process: runs queued jobs and the outbox dispatcher (ARCHITECTURE.md §1).

Run: `uv run python -m app.worker` (from backend/).
"""

import asyncio

import procrastinate

from app.core import housekeeping as _housekeeping  # noqa: F401  # registers the periodic job
from app.core.config import Settings, load_settings
from app.core.db import Database, libpq_url
from app.core.jobs import RETRY, ProcrastinateQueue, job_app
from app.core.logging import configure_logging
from app.core.outbox import run_dispatcher
from app.notifications import jobs as _notification_jobs  # noqa: F401  # registers jobs
from app.registries import oig as _oig  # noqa: F401  # registers the weekly list refresh


async def run(settings: Settings) -> None:
    configure_logging(settings.log_level)
    RETRY.max_attempts = settings.job_max_attempts
    db = Database(settings)
    dispatcher = asyncio.create_task(
        run_dispatcher(
            db,
            ProcrastinateQueue(),
            interval_ms=settings.outbox_poll_interval_ms,
            max_attempts=settings.job_max_attempts,
        )
    )
    try:
        connector = procrastinate.PsycopgConnector(conninfo=libpq_url(settings))
        with job_app.replace_connector(connector):
            async with job_app.open_async():
                # Stops gracefully on SIGINT/SIGTERM (Procrastinate's signal handlers).
                await job_app.run_worker_async(additional_context={"db": db, "settings": settings})
    finally:
        dispatcher.cancel()
        await db.dispose()


if __name__ == "__main__":
    # psycopg's async mode needs the selector loop (Windows defaults to Proactor).
    asyncio.run(run(load_settings()), loop_factory=asyncio.SelectorEventLoop)
