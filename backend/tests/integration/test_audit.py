"""Audit trail: record(), denial auditing, and append-only enforcement on real Postgres."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
import pytest_asyncio
import structlog
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from testcontainers.community.postgres import PostgresContainer

from app.audit.service import record
from app.authz.domain import Action, Resource
from app.authz.service import authorize
from app.core.config import Settings
from app.core.db import Database
from app.core.errors import AppError, ErrorCode
from app.identity.domain import Principal, Role
from tests.integration.pg import MIGRATOR_LOGIN, url_for

pytestmark = pytest.mark.asyncio


def uid(n: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-7000-8000-{0x200000 + n:012x}")


ORG, OTHER_ORG = uid(0xA), uid(0xB)
HR_USER, CO_USER = uid(1), uid(2)


def as_role(role: Role, user: uuid.UUID) -> Principal:
    return Principal(user_id=user, org_id=ORG, role=role, employee_id=None, request_id="r")


HR, CO = as_role("hr", HR_USER), as_role("compliance_officer", CO_USER)


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Audit Org', 'UTC'),"
            " (%s, 'Audit Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


def audit_rows(container: PostgresContainer, action: str) -> list[dict[str, Any]]:
    with psycopg.connect(container.get_connection_url()) as conn:
        cur = conn.execute(
            "SELECT org_id, user_id, actor_type, resource, resource_id, detail, request_id"
            " FROM audit_log WHERE org_id = %s AND action = %s ORDER BY id",
            (ORG, action),
        )
        names = [c.name for c in cur.description or []]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


async def test_record_writes_the_row_in_the_callers_transaction(
    db: Database, seeded: PostgresContainer
) -> None:
    structlog.contextvars.bind_contextvars(request_id="req-audit-1")
    try:
        async with db.unit_of_work(HR.rls()) as session:
            await record(session, HR, "document.upload", "document", uid(0xD1), {"page_count": 2})
    finally:
        structlog.contextvars.clear_contextvars()

    [row] = audit_rows(seeded, "document.upload")
    assert row == {
        "org_id": ORG, "user_id": HR_USER, "actor_type": "user", "resource": "document",
        "resource_id": str(uid(0xD1)), "detail": {"page_count": 2}, "request_id": "req-audit-1",
    }  # fmt: skip


async def test_rolled_back_action_leaves_no_audit_row(
    db: Database, seeded: PostgresContainer
) -> None:
    async def act_then_fail() -> None:
        async with db.unit_of_work(HR.rls()) as session:
            await record(session, HR, "employee.create", "employee", uid(0xE1))
            raise ValueError("the action failed")

    with pytest.raises(ValueError, match="the action failed"):
        await act_then_fail()

    assert audit_rows(seeded, "employee.create") == []


async def test_detail_is_masked_before_it_is_stored(
    db: Database, seeded: PostgresContainer
) -> None:
    async with db.unit_of_work(HR.rls()) as session:
        await record(
            session, HR, "employee.update", "employee", uid(0xE2),
            {"holder": "Test Person", "field_count": 3, "note": "call test.person@example.com"},
        )  # fmt: skip

    [row] = audit_rows(seeded, "employee.update")
    assert row["detail"] == {"holder": "[MASKED]", "field_count": 3, "note": "[MASKED]"}


async def test_denial_is_audited_even_though_the_request_fails(
    db: Database, seeded: PostgresContainer
) -> None:
    other_orgs_document = Resource("document", OTHER_ORG, id=uid(0xD9))

    with pytest.raises(AppError) as raised:
        await authorize(db, HR, Action.DOCUMENT_PREVIEW, other_orgs_document)

    assert raised.value.code == ErrorCode.NOT_FOUND
    [row] = audit_rows(seeded, "authz.denied")
    assert (row["resource"], row["resource_id"]) == ("document", str(uid(0xD9)))
    assert row["detail"] == {"action": "document.preview", "reason_code": "not_visible"}


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET action = 'tampered'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
    ids=["update", "delete", "truncate"],
)
@pytest.mark.parametrize("principal", [HR, CO], ids=["hr", "compliance_officer"])
async def test_audit_log_is_append_only_for_the_app(
    db: Database, principal: Principal, statement: str
) -> None:
    async def tamper() -> None:
        async with db.unit_of_work(principal.rls()) as session:
            await session.execute(text(statement))

    with pytest.raises(ProgrammingError, match="permission denied"):
        await tamper()


async def test_table_owner_cannot_update_delete_or_truncate_audit_rows(
    seeded: PostgresContainer,
) -> None:
    # The migration login owns the table, but FORCE RLS with no UPDATE/DELETE policy
    # leaves it no rows to change, and a trigger refuses TRUNCATE (which ignores RLS).
    url = url_for(seeded, MIGRATOR_LOGIN).replace("postgresql+psycopg", "postgresql")
    with psycopg.connect(seeded.get_connection_url()) as conn:
        conn.execute(
            "INSERT INTO audit_log (org_id, actor_type, action, resource)"
            " VALUES (%s, 'user', 'owner.probe', 'user')",
            (ORG,),
        )
        before = conn.execute("SELECT count(*) FROM audit_log").fetchone()
    with psycopg.connect(url, autocommit=True) as conn:
        updated = conn.execute("UPDATE audit_log SET action = 'tampered'").rowcount
        deleted = conn.execute("DELETE FROM audit_log").rowcount
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            conn.execute("TRUNCATE audit_log")
    with psycopg.connect(seeded.get_connection_url()) as conn:
        after = conn.execute("SELECT count(*) FROM audit_log").fetchone()

    assert (updated, deleted) == (0, 0)
    assert before == after != (0,)
