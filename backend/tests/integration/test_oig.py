"""OIG list loader, lookup and the `oig_exclusions` RLS policy (T4.7). Synthetic rows."""

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import Database, RlsContext
from app.registries.oig import SYSTEM, BadExclusionFileError, find, refresh
from tests.integration.pg import APP_LOGIN, db_url
from tests.unit.registries.test_oig import csv_text, row

pytestmark = pytest.mark.asyncio

URL = "https://oig.test/UPDATED.csv"
NPI = "1234567893"  # synthetic


@pytest_asyncio.fixture
async def db(
    db_settings: Settings, postgres: PostgresContainer, fresh_db: str
) -> AsyncIterator[Database]:
    url = SecretStr(db_url(postgres, APP_LOGIN, fresh_db))
    database = Database(db_settings.model_copy(update={"database_url": url}))
    yield database
    await database.dispose()


async def load(db: Database, content: str, *, min_rows: int = 2) -> int:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, text=content))
    async with httpx.AsyncClient(transport=transport) as http:
        return await refresh(db, http, URL, min_rows=min_rows)


async def count(db: Database, ctx: RlsContext = SYSTEM) -> int:
    async with db.unit_of_work(ctx) as session:
        result = await session.execute(text("SELECT count(*) FROM oig_exclusions"))
        return int(result.scalar_one())


async def test_refresh_replaces_the_list_and_lookups_match(db: Database) -> None:
    assert await load(db, csv_text(row(last="OLD"), row(last="OLDER"))) == 2
    assert await load(db, csv_text(row(npi=NPI), row(last="SMITH", first="ALEX"))) == 2

    async with db.unit_of_work(SYSTEM) as session:
        by_npi = await find(session, NPI, "Someone", "Else")
        by_name = await find(session, None, "alex", "smith")
        clear = await find(session, "9999999995", "Old", "Old")

    assert await count(db) == 2  # the old rows are gone
    assert (by_npi.npi_match, by_name.name_match, by_name.npi_match) == (True, True, False)
    assert (clear.npi_match, clear.name_match, clear.loaded_at is not None) == (
        False, False, True
    )  # fmt: skip


async def test_a_bad_file_keeps_the_old_list(db: Database) -> None:
    await load(db, csv_text(row(), row(last="OTHER")))

    with pytest.raises(BadExclusionFileError):
        await load(db, csv_text(row()), min_rows=2)

    assert await count(db) == 2


async def test_no_source_url_skips(db: Database) -> None:
    async with httpx.AsyncClient() as http:
        assert await refresh(db, http, None) == 0


@pytest.mark.parametrize("role", ["hr", "compliance_officer", "nurse", "admin"])
async def test_only_system_reads_or_writes_the_list(db: Database, role: str) -> None:
    await load(db, csv_text(row(), row(last="OTHER")))
    ctx = RlsContext(uuid.uuid4(), role, uuid.uuid4())  # type: ignore[arg-type]

    assert await count(db, ctx) == 0
    with pytest.raises(DBAPIError, match="row-level security"):
        async with db.unit_of_work(ctx) as session:
            await session.execute(text("INSERT INTO oig_exclusions (last_name) VALUES ('X')"))
