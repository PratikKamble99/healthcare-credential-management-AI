"""Migration 0001: constraints and smoke checks of its RLS policies.
The full per-table, per-role RLS suite is test_rls.py."""

import uuid
from collections.abc import AsyncIterator

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import Database, RlsContext
from tests.integration.pg import insert_employee

pytestmark = pytest.mark.asyncio


def uid(n: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-7000-8000-{n:012x}")


ORG_A, ORG_B = uid(0xA), uid(0xB)
ADMIN_A, HR_A, NURSE_A, CO_A, USER_B = uid(1), uid(2), uid(3), uid(4), uid(5)
EMPLOYEE_A = uid(0xE1)

AS_ADMIN = RlsContext(org_id=ORG_A, role="admin", user_id=ADMIN_A)
AS_HR = RlsContext(org_id=ORG_A, role="hr", user_id=HR_A)
AS_NURSE = RlsContext(org_id=ORG_A, role="nurse", user_id=NURSE_A, employee_id=EMPLOYEE_A)
AS_CO = RlsContext(org_id=ORG_A, role="compliance_officer", user_id=CO_A)
AS_SYSTEM = RlsContext(org_id=ORG_A, role="system")

USER_ROW = (
    "INSERT INTO users (id, org_id, email, display_name, role, status, employee_id,"
    " invited_at, invite_expires_at) VALUES (%s, %s, %s, 'Synthetic', %s, 'invited', %s,"
    " now(), now() + interval '14 days')"
)


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    """Synthetic rows written as superuser (bypasses RLS)."""
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES"
            " (%s, 'Org A', 'UTC'), (%s, 'Org B', 'UTC')",
            (ORG_A, ORG_B),
        )
        insert_employee(conn, EMPLOYEE_A, ORG_A)
        for user_id, org, role, employee in (
            (ADMIN_A, ORG_A, "admin", None),
            (HR_A, ORG_A, "hr", None),
            (NURSE_A, ORG_A, "nurse", EMPLOYEE_A),
            (CO_A, ORG_A, "compliance_officer", None),
            (USER_B, ORG_B, "hr", None),
        ):
            conn.execute(USER_ROW, (user_id, org, f"u{user_id.int}@example.com", role, employee))
        conn.execute(
            "INSERT INTO audit_log (org_id, actor_type, action, resource) VALUES"
            " (%s, 'user', 'user.invite', 'user'), (%s, 'user', 'document.preview', 'document'),"
            " (%s, 'user', 'user.invite', 'user')",
            (ORG_A, ORG_A, ORG_B),
        )
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


async def rows(db: Database, ctx: RlsContext, sql: str) -> list[object]:
    async with db.unit_of_work(ctx) as session:
        return list((await session.execute(text(sql))).scalars().all())


async def test_nurse_sees_only_own_user_row(db: Database) -> None:
    assert await rows(db, AS_NURSE, "SELECT id FROM users") == [NURSE_A]


async def test_admin_sees_all_users_in_own_org_only(db: Database) -> None:
    ids = await rows(db, AS_ADMIN, "SELECT id FROM users")

    assert set(ids) == {ADMIN_A, HR_A, NURSE_A, CO_A}


async def test_everyone_sees_only_their_own_organization(db: Database) -> None:
    assert await rows(db, AS_HR, "SELECT id FROM organizations") == [ORG_A]


async def test_non_admin_cannot_change_users(db: Database) -> None:
    async with db.unit_of_work(AS_HR) as session:
        result = await session.execute(
            text("UPDATE users SET display_name = 'x' WHERE id = :id"), {"id": HR_A}
        )

    assert result.rowcount == 0  # type: ignore[attr-defined]  # CursorResult at runtime


async def test_admin_of_another_org_sees_none_of_these_users(db: Database) -> None:
    nobody = RlsContext(org_id=uid(0xDEAD), role="admin", user_id=uid(0xDEAD))

    assert await rows(db, nobody, "SELECT id FROM users") == []


async def test_audit_log_is_readable_by_compliance_only_admin_sees_user_events(
    db: Database,
) -> None:
    assert await rows(db, AS_HR, "SELECT action FROM audit_log") == []
    assert sorted(await rows(db, AS_CO, "SELECT action FROM audit_log")) == [  # type: ignore[type-var]
        "document.preview",
        "user.invite",
    ]
    assert await rows(db, AS_ADMIN, "SELECT action FROM audit_log") == ["user.invite"]


async def test_audit_log_accepts_inserts_but_never_updates(db: Database) -> None:
    async with db.unit_of_work(AS_HR) as session:
        await session.execute(
            text(
                "INSERT INTO audit_log (org_id, user_id, actor_type, action, resource)"
                " VALUES (:org, :user, 'user', 'document.upload', 'document')"
            ),
            {"org": ORG_A, "user": HR_A},
        )

    async def update_audit() -> None:
        async with db.unit_of_work(AS_CO) as session:
            await session.execute(text("UPDATE audit_log SET action = 'tampered'"))

    with pytest.raises(ProgrammingError, match="permission denied"):
        await update_audit()


async def test_outbox_is_written_by_anyone_but_read_only_by_the_dispatcher(db: Database) -> None:
    async with db.unit_of_work(AS_HR) as session:
        await session.execute(
            text("INSERT INTO outbox (id, org_id, kind, payload) VALUES (:id, :org, 'test', '{}')"),
            {"id": uid(0x0B), "org": ORG_A},
        )

    assert await rows(db, AS_HR, "SELECT id FROM outbox") == []
    assert await rows(db, AS_SYSTEM, "SELECT id FROM outbox") == [uid(0x0B)]


async def test_writing_a_row_for_another_org_is_refused(db: Database) -> None:
    async def insert_for_org_b() -> None:
        async with db.unit_of_work(AS_HR) as session:
            await session.execute(
                text(
                    "INSERT INTO outbox (id, org_id, kind, payload) VALUES (:id, :org, 't', '{}')"
                ),
                {"id": uid(0x0C), "org": ORG_B},
            )

    with pytest.raises(DBAPIError, match="row-level security"):
        await insert_for_org_b()


async def test_nurse_without_employee_link_is_rejected(db: Database) -> None:
    async def insert_unlinked_nurse() -> None:
        async with db.unit_of_work(AS_ADMIN) as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, org_id, email, display_name, role, status,"
                    " invited_at, invite_expires_at) VALUES (:id, :org, 'n2@example.com',"
                    " 'Synthetic', 'nurse', 'invited', now(), now())"
                ),
                {"id": uid(0x99), "org": ORG_A},
            )

    with pytest.raises(DBAPIError, match="ck_users_nurse_has_employee"):
        await insert_unlinked_nurse()


async def test_emails_are_unique_per_org_ignoring_case(db: Database) -> None:
    async def insert_duplicate_email() -> None:
        async with db.unit_of_work(AS_ADMIN) as session:
            await session.execute(
                text(
                    "INSERT INTO users (id, org_id, email, display_name, role, status,"
                    " invited_at, invite_expires_at) VALUES (:id, :org, :email,"
                    " 'Synthetic', 'hr', 'invited', now(), now())"
                ),
                {"id": uid(0x98), "org": ORG_A, "email": f"U{HR_A.int}@EXAMPLE.COM"},
            )

    with pytest.raises(DBAPIError, match="uq_users_org_email"):
        await insert_duplicate_email()
