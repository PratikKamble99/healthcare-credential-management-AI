import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import InvalidRequestError
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import (
    Database,
    RlsContext,
    RlsContextMissingError,
    UnsafeDatabaseLoginError,
)
from tests.integration.pg import APP_LOGIN, BYPASS_LOGIN, SUPERUSER, url_for

pytestmark = pytest.mark.asyncio

ORG_A = uuid.UUID("00000000-0000-7000-8000-00000000000a")
ORG_B = uuid.UUID("00000000-0000-7000-8000-00000000000b")
EMPLOYEE = uuid.UUID("00000000-0000-7000-8000-0000000000e1")
NURSE_USER = uuid.UUID("00000000-0000-7000-8000-0000000000f1")
HR_USER = uuid.UUID("00000000-0000-7000-8000-0000000000f2")
NURSE_A = RlsContext(org_id=ORG_A, role="nurse", user_id=NURSE_USER, employee_id=EMPLOYEE)
HR_A = RlsContext(org_id=ORG_A, role="hr", user_id=HR_USER)
SYSTEM_A = RlsContext(org_id=ORG_A, role="system")

INSERT_LABEL = text("INSERT INTO rls_probe VALUES (:org, :label)")
READ_SETTINGS = text(
    "SELECT current_setting('app.org_id', true), current_setting('app.role', true),"
    " current_setting('app.user_id', true), current_setting('app.employee_id', true)"
)


@pytest.fixture(scope="module")
def probe_table(postgres: PostgresContainer) -> None:
    """A table with a forced RLS policy, like the real ones T1.5 will create."""
    with psycopg.connect(postgres.get_connection_url(), autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS rls_probe")
        conn.execute("CREATE TABLE rls_probe (org_id uuid NOT NULL, label text NOT NULL)")
        conn.execute("ALTER TABLE rls_probe ENABLE ROW LEVEL SECURITY")
        conn.execute("ALTER TABLE rls_probe FORCE ROW LEVEL SECURITY")
        conn.execute(
            "CREATE POLICY org_isolation ON rls_probe USING"
            " (org_id = NULLIF(current_setting('app.org_id', true), '')::uuid)"
        )
        conn.execute(f"GRANT SELECT, INSERT ON rls_probe TO {APP_LOGIN[0]}")
        conn.execute("INSERT INTO rls_probe VALUES (%s, 'seed-a'), (%s, 'seed-b')", (ORG_A, ORG_B))


@pytest_asyncio.fixture
async def db(db_settings: Settings) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


async def test_transaction_carries_rls_values(db: Database) -> None:
    async with db.unit_of_work(NURSE_A) as session:
        row = (await session.execute(READ_SETTINGS)).one()

    assert tuple(row) == (str(ORG_A), "nurse", str(NURSE_USER), str(EMPLOYEE))


async def test_missing_user_and_employee_are_empty_settings(db: Database) -> None:
    async with db.unit_of_work(SYSTEM_A) as session:
        row = (await session.execute(READ_SETTINGS)).one()

    assert (row[2], row[3]) == ("", "")


async def test_missing_employee_is_an_empty_setting(db: Database) -> None:
    async with db.unit_of_work(HR_A) as session:
        row = (await session.execute(READ_SETTINGS)).one()

    assert (row[2], row[3]) == (str(HR_USER), "")


async def test_values_do_not_outlive_the_transaction(db: Database) -> None:
    async with db.unit_of_work(NURSE_A) as session:
        await session.execute(READ_SETTINGS)

    # pool_size reuses the same physical connection; the values must be gone.
    async with db.engine.connect() as conn:
        row = (await conn.execute(READ_SETTINGS)).one()

    assert row[0] in ("", None)


async def test_code_cannot_commit_early_and_keep_going_inside_a_unit_of_work(
    db: Database,
) -> None:
    async def commit_early_then_query() -> None:
        async with db.unit_of_work(NURSE_A) as session:
            await session.commit()  # repositories must never do this
            await session.execute(READ_SETTINGS)

    with pytest.raises(InvalidRequestError):
        await commit_early_then_query()


async def test_every_transaction_of_a_session_gets_the_values(db: Database) -> None:
    async with db._sessions(info={"rls": NURSE_A}) as session:
        await session.execute(READ_SETTINGS)
        await session.commit()
        row = (await session.execute(READ_SETTINGS)).one()  # a new transaction

    assert row[0] == str(ORG_A)


async def test_session_without_context_cannot_start_a_transaction(db: Database) -> None:
    async with db._sessions() as session:  # bypassing unit_of_work on purpose
        with pytest.raises(RlsContextMissingError):
            await session.execute(text("SELECT 1"))


@pytest.mark.usefixtures("probe_table")
async def test_rls_policy_only_shows_the_context_org(db: Database) -> None:
    async with db.unit_of_work(HR_A) as session:
        labels = (await session.execute(text("SELECT label FROM rls_probe"))).scalars().all()

    assert labels == ["seed-a"]


@pytest.mark.usefixtures("probe_table")
async def test_unit_of_work_commits_on_success(db: Database) -> None:
    async with db.unit_of_work(HR_A) as session:
        await session.execute(INSERT_LABEL, {"org": ORG_A, "label": "committed"})

    async with db.unit_of_work(HR_A) as session:
        labels = (await session.execute(text("SELECT label FROM rls_probe"))).scalars().all()
    assert "committed" in labels


@pytest.mark.usefixtures("probe_table")
async def test_unit_of_work_rolls_back_on_error(db: Database) -> None:
    async def insert_then_fail() -> None:
        async with db.unit_of_work(HR_A) as session:
            await session.execute(INSERT_LABEL, {"org": ORG_A, "label": "rolled-back"})
            raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        await insert_then_fail()

    async with db.unit_of_work(HR_A) as session:
        labels = (await session.execute(text("SELECT label FROM rls_probe"))).scalars().all()
    assert "rolled-back" not in labels


@pytest.mark.parametrize("login", ["superuser", "bypassrls"])
async def test_login_that_can_bypass_rls_is_refused(
    db_settings: Settings, postgres: PostgresContainer, login: str
) -> None:
    url = url_for(postgres, SUPERUSER if login == "superuser" else BYPASS_LOGIN)
    unsafe = Database(db_settings.model_copy(update={"database_url": SecretStr(url)}))
    try:
        with pytest.raises(UnsafeDatabaseLoginError):
            async with unsafe.unit_of_work(HR_A) as session:
                await session.execute(text("SELECT 1"))
    finally:
        await unsafe.dispose()
