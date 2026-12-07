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
from datetime import UTC, datetime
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
ORG_A_EMPLOYEES = {"rls-emp-nurse", "rls-emp-other"}
# "rls-doc-free" has no credential yet, so inserting a credential has a document to use.
ORG_A_DOCUMENTS = {"rls-doc-nurse", "rls-doc-other", "rls-doc-free"}
OTHER_EMPLOYEE, EMPLOYEE_B = uuid.uuid4(), uuid.uuid4()
DOCS = {label: uuid.uuid4() for label in ("nurse", "other", "free", "b")}
RUNS = {label: uuid.uuid4() for label in ("nurse", "other", "b")}
# step label, org, kind, required_role, requested_for (USERS key), decided
APPROVALS = [
    ("rls-appr-hr", ORG_A, "low_confidence", "hr", None, False),
    ("rls-appr-hr-done", ORG_A, "low_confidence", "hr", None, True),
    ("rls-appr-co", ORG_A, "failed_verification", "compliance_officer", None, False),
    ("rls-appr-chat-nurse", ORG_A, "chat_confirmation", "nurse", "nurse", False),
    ("rls-appr-chat-hr", ORG_A, "chat_confirmation", "hr", "hr", False),
    ("rls-appr-b", ORG_B, "low_confidence", "hr", None, False),
]
APPROVALS_A = {step for step, org, *_ in APPROVALS if org == ORG_A}


def verification_table(name: str, label: str, insert: str, prefix: str) -> Table:
    """credentials, runs, checks, corrections: one row per seeded document (or run) in
    each org. HR and system write in org, CO reads in org, the nurse reads own (0013)."""
    org_a = {f"rls-{prefix}-nurse", f"rls-{prefix}-other"}
    return Table(
        name, label, insert,
        select={"hr": org_a, "compliance_officer": org_a, "system": org_a,
                "nurse": {f"rls-{prefix}-nurse"}},
        may_insert={"hr", "system"},
        update={"hr": 2, "system": 2},
    )  # fmt: skip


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
    Table(
        "employees", "first_name",
        "INSERT INTO employees (id, org_id, first_name, last_name, email, job_role) VALUES"
        " (gen_random_uuid(), :org, 'n', 'n', gen_random_uuid() || '@example.com', 'r')",
        select={**{role: ORG_A_EMPLOYEES for role in ROLES}, "nurse": {"rls-emp-nurse"}},
        may_insert={"hr", "system"},
        update={"hr": 2, "system": 2},
    ),
    Table(
        "required_credentials", "credential_type",
        "INSERT INTO required_credentials (org_id, job_role, credential_type)"
        " VALUES (:org, 'r', gen_random_uuid()::text)",
        select={role: {"rls-req-a"} for role in ("hr", "nurse", "compliance_officer", "system")},
        # Compliance Officers replace lists (delete + insert, migration 0012).
        may_insert={"compliance_officer"},
        delete={"compliance_officer": 1},
    ),
    Table(
        "documents", "doc_type",
        # The employee and uploader are looked up under the caller's RLS (system has no user).
        "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
        " sha256, mime_type, size_bytes) VALUES (gen_random_uuid(), :org,"
        " (SELECT id FROM employees WHERE org_id = :org LIMIT 1),"
        " coalesce(CAST(:user AS uuid), (SELECT id FROM users LIMIT 1)),"
        " 'n', 'k', 'h', 'application/pdf', 1)",
        select={
            "hr": ORG_A_DOCUMENTS, "compliance_officer": ORG_A_DOCUMENTS,
            "system": ORG_A_DOCUMENTS, "nurse": {"rls-doc-nurse"},
        },
        may_insert={"hr", "system"},
        update={"hr": 3, "system": 3},
    ),
    verification_table(
        "credentials", "credential_type",
        "INSERT INTO credentials (id, org_id, employee_id, document_id, credential_type)"
        " SELECT gen_random_uuid(), :org, d.employee_id, d.id, 'n' FROM (SELECT 1) AS one"
        " LEFT JOIN documents d ON d.org_id = :org AND d.doc_type = 'rls-doc-free'",
        "cred",
    ),
    verification_table(
        "verification_runs", "summary",
        "INSERT INTO verification_runs (id, org_id, document_id, thread_id, graph_version)"
        " VALUES (gen_random_uuid(), :org, (SELECT id FROM documents WHERE org_id = :org"
        " LIMIT 1), gen_random_uuid()::text, 'v1')",
        "run",
    ),
    verification_table(
        "verification_checks", "check_name",
        "INSERT INTO verification_checks (id, run_id, org_id, check_name, source, result)"
        " VALUES (gen_random_uuid(), (SELECT id FROM verification_runs WHERE org_id = :org"
        " LIMIT 1), :org, 'n', 'rules', 'pass')",
        "check",
    ),
    verification_table(
        "field_corrections", "field",
        "INSERT INTO field_corrections (id, run_id, org_id, field, corrected_by)"
        " VALUES (gen_random_uuid(), (SELECT id FROM verification_runs WHERE org_id = :org"
        " LIMIT 1), :org, 'n', coalesce(CAST(:user AS uuid), (SELECT id FROM users LIMIT 1)))",
        "corr",
    ),
    Table(
        "approvals", "step",
        # A chat confirmation for the caller (system: for any user in the org).
        "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
        " requested_for_user_id, allowed_actions) VALUES (gen_random_uuid(), :org, 't',"
        " 'chat_confirmation', gen_random_uuid()::text,"
        " CASE WHEN rls_role() IN ('hr', 'nurse', 'compliance_officer') THEN rls_role()"
        " ELSE 'hr' END, coalesce(CAST(:user AS uuid), (SELECT id FROM users LIMIT 1)),"
        " '{confirm}')",
        select={
            "hr": {"rls-appr-hr", "rls-appr-hr-done", "rls-appr-chat-hr"},
            "compliance_officer": {"rls-appr-co"},
            "nurse": {"rls-appr-chat-nurse"},
            "system": APPROVALS_A,
        },
        may_insert={"hr", "nurse", "compliance_officer", "system"},
        # People change only pending rows they see; decided rows are final.
        update={"hr": 2, "compliance_officer": 1, "nurse": 1, "system": 5},
    ),
]  # fmt: skip

# Tables without RLS, on purpose.
NO_RLS = {"alembic_version", "roles", "checkpoint_migrations"}  # no org data
# LangGraph checkpoint tables: per-role rules tested in test_checkpoint.py (thread-based).
COVERED_ELSEWHERE = {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "oig_exclusions"}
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
        employees = [
            (NURSE_EMPLOYEE, ORG_A, "rls-emp-nurse"),
            (OTHER_EMPLOYEE, ORG_A, "rls-emp-other"),
            (EMPLOYEE_B, ORG_B, "rls-emp-b"),
        ]
        for employee_id, org, label in employees:
            conn.execute(
                "INSERT INTO employees (id, org_id, first_name, last_name, email, job_role)"
                " VALUES (%s, %s, %s, 'n', %s, 'r')",
                (employee_id, org, label, f"{label}@example.com"),
            )  # fmt: skip
        conn.execute(
            "INSERT INTO required_credentials (org_id, job_role, credential_type) VALUES"
            " (%s, 'r', 'rls-req-a'), (%s, 'r', 'rls-req-b')",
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
        documents = [
            ("nurse", NURSE_EMPLOYEE, ORG_A, USERS["hr"]),
            ("other", OTHER_EMPLOYEE, ORG_A, USERS["hr"]),
            ("free", OTHER_EMPLOYEE, ORG_A, USERS["hr"]),
            ("b", EMPLOYEE_B, ORG_B, USER_B),
        ]
        for label, employee_id, org, uploader in documents:
            conn.execute(
                "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type,"
                " storage_key, sha256, mime_type, size_bytes) VALUES (%s,"
                " %s, %s, %s, %s, 'k', 'h', 'application/pdf', 1)",
                (DOCS[label], org, employee_id, uploader, f"rls-doc-{label}"),
            )  # fmt: skip
        for label, employee_id, org, uploader in documents:
            if label == "free":
                continue
            conn.execute(
                "INSERT INTO credentials (id, org_id, employee_id, document_id, credential_type)"
                " VALUES (gen_random_uuid(), %s, %s, %s, %s)",
                (org, employee_id, DOCS[label], f"rls-cred-{label}"),
            )
            conn.execute(
                "INSERT INTO verification_runs (id, org_id, document_id, thread_id,"
                " graph_version, summary) VALUES (%s, %s, %s, %s, 'v1', %s)",
                (RUNS[label], org, DOCS[label], f"verification:{RUNS[label]}", f"rls-run-{label}"),
            )
            conn.execute(
                "INSERT INTO verification_checks (id, run_id, org_id, check_name, source, result)"
                " VALUES (gen_random_uuid(), %s, %s, %s, 'rules', 'pass')",
                (RUNS[label], org, f"rls-check-{label}"),
            )
            conn.execute(
                "INSERT INTO field_corrections (id, run_id, org_id, field, corrected_by)"
                " VALUES (gen_random_uuid(), %s, %s, %s, %s)",
                (RUNS[label], org, f"rls-corr-{label}", uploader),
            )  # fmt: skip
        for step, org, kind, role, requester, decided in APPROVALS:
            conn.execute(
                "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
                " requested_for_user_id, allowed_actions, status, decided_by, decided_at)"
                " VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, %s, '{approve}', %s, %s, %s)",
                (org, f"thread-{step}", kind, step, role, USERS.get(requester or ""),
                 "approved" if decided else "pending", USERS["hr"] if decided else None,
                 datetime.now(UTC) if decided else None),
            )  # fmt: skip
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
