"""OIG List of Excluded Individuals/Entities (LEIE): loader and lookup [T4.7].

OIG publishes the whole list as one CSV (OIG_EXCLUSIONS_SOURCE_URL, refreshed monthly).
A weekly job (and `make load-oig` for the first load) downloads it and swaps the
`oig_exclusions` copy in one transaction. A file with the wrong header or too few rows is
refused and the old copy stays. Only names, NPI, state and exclusion type/date are kept.

Run: `uv run python -m app.registries.oig` (from backend/).
"""

import asyncio
import csv
import io
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime

import httpx
import procrastinate
import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, SettingsError, load_settings
from app.core.db import Database, RlsContext
from app.core.jobs import RETRY, job_app
from app.core.logging import configure_logging

log = structlog.get_logger()

COLUMN_COUNT = 18
# The columns we read, by position (OIG record layout); the others are not checked.
USED = {0: "LASTNAME", 1: "FIRSTNAME", 2: "MIDNAME", 7: "NPI", 11: "STATE",
        13: "EXCLTYPE", 14: "EXCLDATE"}  # fmt: skip
MIN_ROWS = 10_000  # the real list has ~80k; fewer means a broken download
DOWNLOAD_TIMEOUT_SECONDS = 120
# The table belongs to no org; the policy only checks the role (migration 0014).
SYSTEM = RlsContext(uuid.UUID(int=0), "system")

_DELETE = text("DELETE FROM oig_exclusions")
_INSERT = text(
    "INSERT INTO oig_exclusions"
    " (last_name, first_name, middle_name, npi, state, excl_type, excl_date)"
    " VALUES (:last_name, :first_name, :middle_name, :npi, :state, :excl_type, :excl_date)"
)
_MATCHES = text(
    "SELECT (SELECT max(loaded_at) FROM oig_exclusions) AS loaded_at,"
    " EXISTS (SELECT 1 FROM oig_exclusions WHERE npi = :npi) AS npi_match,"
    " EXISTS (SELECT 1 FROM oig_exclusions WHERE lower(last_name) = lower(:last)"
    "  AND lower(first_name) = lower(:first)) AS name_match"
)


class BadExclusionFileError(ValueError):
    """The download is not a usable LEIE file. The message never holds file content."""


@dataclass(frozen=True)
class ExclusionMatch:
    loaded_at: datetime | None  # None: the list was never loaded
    npi_match: bool
    name_match: bool


def _date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y%m%d").date()  # noqa: DTZ007  # a date only
    except ValueError:  # "" or "00000000" = no date
        return None


def parse(content: str, *, min_rows: int = MIN_ROWS) -> list[dict[str, object]]:
    reader = csv.reader(io.StringIO(content))
    header = [name.strip().upper() for name in next(reader, [])]
    if len(header) != COLUMN_COUNT or any(header[i] != name for i, name in USED.items()):
        raise BadExclusionFileError("unexpected LEIE header")
    rows: list[dict[str, object]] = []
    for row in reader:
        if len(row) != COLUMN_COUNT:
            raise BadExclusionFileError("unexpected LEIE row length")
        last, first, middle, npi = (row[i].strip() for i in (0, 1, 2, 7))
        npi = "" if npi.strip("0") == "" else npi  # "0000000000" = no NPI
        if not (last or npi):  # businesses only: nothing to match a person against
            continue
        rows.append({
            "last_name": last or None, "first_name": first or None,
            "middle_name": middle or None, "npi": npi or None,
            "state": row[11].strip() or None, "excl_type": row[13].strip() or None,
            "excl_date": _date(row[14].strip()),
        })  # fmt: skip
    if len(rows) < min_rows:
        raise BadExclusionFileError("too few LEIE rows")
    return rows


async def replace(db: Database, rows: list[dict[str, object]]) -> None:
    async with db.unit_of_work(SYSTEM) as session:
        await session.execute(_DELETE)
        await session.execute(_INSERT, rows)


async def refresh(
    db: Database, http: httpx.AsyncClient, url: str | None, *, min_rows: int = MIN_ROWS
) -> int:
    """Download and swap in the list; returns the row count (0 = nothing changed)."""
    if not url:
        log.warning("oig.refresh_skipped", reason_code="no_source_url")
        return 0
    response = await http.get(url, timeout=DOWNLOAD_TIMEOUT_SECONDS, follow_redirects=True)
    response.raise_for_status()
    rows = parse(response.text, min_rows=min_rows)
    await replace(db, rows)
    log.info("oig.refresh_done", row_count=len(rows))
    return len(rows)


async def find(session: AsyncSession, npi: str | None, first: str, last: str) -> ExclusionMatch:
    """Run in a `system` unit of work (only that role can read the list)."""
    row = (await session.execute(_MATCHES, {"npi": npi, "first": first, "last": last})).one()
    return ExclusionMatch(row.loaded_at, bool(npi) and row.npi_match, row.name_match)


async def _refresh_with(db: Database, settings: Settings) -> int:
    async with httpx.AsyncClient() as http:
        return await refresh(db, http, settings.oig_exclusions_source_url)


@job_app.periodic(cron="41 3 * * 1")  # weekly; OIG publishes monthly
@job_app.task(name="registries.oig_refresh", pass_context=True, retry=RETRY)
async def oig_refresh(context: procrastinate.JobContext, timestamp: int) -> None:
    extra = context.additional_context
    await _refresh_with(extra["db"], extra["settings"])


async def _run() -> int:
    settings = load_settings()
    db = Database(settings)
    try:
        await _refresh_with(db, settings)
    finally:
        await db.dispose()
    return 0


def main() -> int:
    configure_logging("INFO")
    try:
        # psycopg's async mode needs the selector loop (Windows defaults to Proactor).
        return asyncio.run(_run(), loop_factory=asyncio.SelectorEventLoop)
    except SettingsError as exc:
        log.error(str(exc), reason_code="settings")  # names settings, never values
        return 1


if __name__ == "__main__":
    sys.exit(main())
