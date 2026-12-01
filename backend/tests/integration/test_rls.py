"""RLS suite (DATABASE.md §4, AUTH.md §6): for every table and every role, raw SQL as the
app login sees and changes only the rows the policy table allows.

Each table seeds labelled rows in ORG_A (the caller's org) and ORG_B. Statements filter on
the label column, as real code filters on columns, so SELECT policies apply to UPDATE and
DELETE too. A refusal is either "permission denied" (no grant), an RLS violation, or zero
rows. Changes are rolled back after each case.
"""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, get_args

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.db import Database, DbRole, RlsContext

pytestmark = pytest.mark.asyncio

ROLES: tuple[DbRole, ...] = get_args(DbRole)
ORG_A, ORG_B = uuid.uuid4(), uuid.uuid4()
USERS = {role: uuid.uuid4() for role in ("hr", "nurse", "compliance_officer", "admin")}
USER_B = uuid.uuid4()
NURSE_EMPLOYEE = uuid.uuid4()


def caller(role: DbRole) -> RlsContext:
    if role == "system":
        return RlsContext(ORG_A, "system")
    return RlsContext(
        ORG_A, role, user_id=USERS[role], employee_id=NURSE_EMPLOYEE if role == "nurse" else None
    )


@dataclass(frozen=True)
class Table:
    name: str
    label: str  # column holding the seeded row labels
    insert: str  # parameters: :org, :user
    select: dict[DbRole, set[str]]  # visible ORG_A labels; missing role = none
    may_insert: set[DbRole] = field(default_factory=set)
    update: dict[DbRole, int] = field(default_factory=dict)  # rows changed; missing = 0
    delete: dict[DbRole, int] = field(default_factory=dict)


ALL = set(ROLES)
PEOPLE: set[DbRole] = {"hr", "nurse", "compliance_officer", "admin"}
ALL_A_USERS = {"rls-hr", "rls-nurse", "rls-compliance_officer", "rls-admin"}

TABLES = [
    Table(
        "organizations", "name",
        "INSERT INTO organizations (id, name, timezone) VALUES (gen_random_uuid(), 'n', 'UTC')",
        select={role: {"rls-org-a"} for role in ROLES},
    ),
    Table(
        "users", "display_name",
        "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
        " invite_expires_at) VALUES (gen_random_uuid(), :org, gen_random_uuid() || '@example.com',"
        " 'n', 'hr', 'invited', now(), now())",
        select={
            "hr": {"rls-hr"}, "nurse": {"rls-nurse"},
            "compliance_officer": {"rls-compliance_officer"},
            "admin": ALL_A_USERS, "system": ALL_A_USERS,
        },
        may_insert={"admin"},
        update={"admin": 4},
    ),
    Table(
        "feature_flags", "key",
        "INSERT INTO feature_flags (org_id, key) VALUES (:org, gen_random_uuid()::text)",
        select={role: {"rls-flag-a"} for role in ROLES},
        may_insert={"admin"},
        update={"admin": 1},
    ),
    Table(
        "audit_log", "action",
        "INSERT INTO audit_log (org_id, actor_type, action, resource)"
        " VALUES (:org, 'user', 'n', 'user')",
        select={
            "compliance_officer": {"rls-audit-user", "rls-audit-doc"},
            "admin": {"rls-audit-user"},
        },
        may_insert=ALL,
    ),
    Table(
        "outbox", "kind",
        "INSERT INTO outbox (id, org_id, kind, payload)"
        " VALUES (gen_random_uuid(), :org, 'n', '{}')",
        select={"system": {"rls-outbox-a"}},
        may_insert=ALL,
        update={"system": 1},
        delete={"system": 1},  # sent rows only (migration 0009); the seeded rows are sent
    ),
    Table(
        "idempotency_keys", "key",
        "INSERT INTO idempotency_keys (org_id, user_id, key, endpoint, request_hash)"
        " VALUES (:org, :user, gen_random_uuid()::text, 'e', 'h')",
        # Each person's own keys; HR also has a live (unexpired) key. System (the expiry
        # job) sees and deletes only expired keys (migration 0004).
        select={
            **{role: {f"rls-key-{role}"} for role in PEOPLE},
            "hr": {"rls-key-hr", "rls-key-live"},
            "system": {f"rls-key-{role}" for role in PEOPLE},
        },
        may_insert=PEOPLE,
        update={**{role: 1 for role in PEOPLE}, "hr": 2},
        delete={**{role: 1 for role in PEOPLE}, "hr": 2, "system": 4},
    ),
]  # fmt: skip

# Tables without RLS, on purpose.
NO_RLS = {"alembic_version", "roles", "checkpoint_migrations"}  # no org data
# LangGraph checkpoint tables: per-role rules tested in test_checkpoint.py (thread-based).
COVERED_ELSEWHERE = {"checkpoints", "checkpoint_blobs", "checkpoint_writes"}
TEST_TABLES = {"rls_probe"}  # created by test_db.py
NO_RLS_PREFIX = "procrastinate_"  # job queue: arguments hold IDs only (migration 0003)


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    """Labelled rows in both orgs, written as superuser (bypasses RLS)."""
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES"
            " (%s, 'rls-org-a', 'UTC'), (%s, 'rls-org-b', 'UTC')",
            (ORG_A, ORG_B),
        )
        people = [(u, ORG_A, role, f"rls-{role}") for role, u in USERS.items()]
        for user_id, org, role, label in [*people, (USER_B, ORG_B, "hr", "rls-user-b")]:
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, employee_id,"
                " invited_at, invite_expires_at) VALUES (%s, %s, %s, %s, %s, 'invited', %s,"
                " now(), now())",
                (user_id, org, f"{label}-{org}@example.com", label, role,
                 NURSE_EMPLOYEE if role == "nurse" else None),
            )  # fmt: skip
        conn.execute(
            "INSERT INTO feature_flags (org_id, key) VALUES (%s, 'rls-flag-a'), (%s, 'rls-flag-b')",
            (ORG_A, ORG_B),
        )
        conn.execute(
            "INSERT INTO audit_log (org_id, actor_type, action, resource) VALUES"
            " (%s, 'user', 'rls-audit-user', 'user'), (%s, 'user', 'rls-audit-doc', 'document'),"
            " (%s, 'user', 'rls-audit-b', 'user')",
            (ORG_A, ORG_A, ORG_B),
        )
        conn.execute(
            "INSERT INTO outbox (id, org_id, kind, payload, dispatched_at) VALUES"
            " (gen_random_uuid(), %s, 'rls-outbox-a', '{}', now()),"
            " (gen_random_uuid(), %s, 'rls-outbox-b', '{}', now())",
            (ORG_A, ORG_B),
        )
        for role, user_id in [*USERS.items(), ("b", USER_B)]:
            conn.execute(
                "INSERT INTO idempotency_keys (org_id, user_id, key, endpoint, request_hash,"
                " created_at) VALUES (%s, %s, %s, 'e', 'h', now() - interval '2 days')",
                (ORG_B if role == "b" else ORG_A, user_id, f"rls-key-{role}"),
            )
        conn.execute(
            "INSERT INTO idempotency_keys (org_id, user_id, key, endpoint, request_hash)"
            " VALUES (%s, %s, 'rls-key-live', 'e', 'h')",
            (ORG_A, USERS["hr"]),
        )
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    database = Database(db_settings)
    yield database
    await database.dispose()


class _RollbackError(Exception):
    """Raised to roll a case back after measuring it."""


REFUSALS = ("permission denied", "row-level security", "violates not-null")


async def changed_rows(db: Database, ctx: RlsContext, sql: str, **params: Any) -> int | None:
    """Rows changed by `sql` (then rolled back), or None if the database refused it."""
    result: list[int] = []
    try:
        async with db.unit_of_work(ctx) as session:
            outcome = await session.execute(text(sql), params)
            result.append(outcome.rowcount)  # type: ignore[attr-defined]  # CursorResult
            raise _RollbackError
    except _RollbackError:
        return result[0]
    except DBAPIError as exc:
        if any(reason in str(exc.orig) for reason in REFUSALS):
            return None
        raise


def sql(template: str, table: Table) -> str:
    # Table and column names come from the constants above, never from input.
    return template.format(table=table.name, label=table.label)


CASES = [pytest.param(t, role, id=f"{t.name} | {role}") for t in TABLES for role in ROLES]


@pytest.mark.parametrize(("table", "role"), CASES)
async def test_select_returns_only_allowed_rows(db: Database, table: Table, role: DbRole) -> None:
    async with db.unit_of_work(caller(role)) as session:
        result = await session.execute(text(sql("SELECT {label} FROM {table}", table)))
        labels = set(result.scalars())

    assert {x for x in labels if x.startswith("rls-")} == table.select.get(role, set())


@pytest.mark.parametrize(("table", "role"), CASES)
async def test_insert_only_where_allowed_and_never_into_another_org(
    db: Database, table: Table, role: DbRole
) -> None:
    ctx = caller(role)

    own_org = await changed_rows(db, ctx, table.insert, org=ORG_A, user=ctx.user_id)
    other_org = await changed_rows(db, ctx, table.insert, org=ORG_B, user=ctx.user_id)

    assert own_org == (1 if role in table.may_insert else None)
    assert other_org is None


@pytest.mark.parametrize(("table", "role"), CASES)
async def test_update_changes_only_allowed_rows(db: Database, table: Table, role: DbRole) -> None:
    update = sql("UPDATE {table} SET {label} = {label} WHERE {label} LIKE 'rls-%'", table)

    assert (await changed_rows(db, caller(role), update) or 0) == table.update.get(role, 0)


@pytest.mark.parametrize(("table", "role"), CASES)
async def test_delete_removes_only_allowed_rows(db: Database, table: Table, role: DbRole) -> None:
    delete = sql("DELETE FROM {table} WHERE {label} LIKE 'rls-%'", table)

    assert (await changed_rows(db, caller(role), delete) or 0) == table.delete.get(role, 0)


async def test_without_rls_values_every_table_is_empty(db: Database) -> None:
    async with db.engine.connect() as conn:  # app login, no RLS values set
        for table in TABLES:
            count = await conn.execute(text(sql("SELECT count(*) FROM {table}", table)))
            assert count.scalar_one() == 0, table.name


async def test_every_table_has_forced_rls_and_is_in_this_suite(db: Database) -> None:
    async with db.engine.connect() as conn:  # the catalog is readable by the app login
        rows = await conn.execute(
            text(
                "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
                " WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace"
            )
        )
    checked = {
        name: (enabled, forced)
        for name, enabled, forced in rows
        if name not in NO_RLS | TEST_TABLES and not name.startswith(NO_RLS_PREFIX)
    }

    expected = {table.name for table in TABLES} | COVERED_ELSEWHERE
    assert set(checked) == expected, "add new tables to TABLES"
    assert all(flags == (True, True) for flags in checked.values()), checked
