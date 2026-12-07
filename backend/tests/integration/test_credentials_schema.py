"""Migration 0013 integrity rules the RLS suite does not cover: a credential always
belongs to its document's employee, and verification rows never point into another org.
Run as superuser (RLS bypassed), so only the constraints are under test."""

import uuid
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from tests.integration.pg import insert_employee

ORG_A, ORG_B = uuid.uuid4(), uuid.uuid4()
EMP_A, EMP_A2, EMP_B = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
USER_A = uuid.uuid4()
DOC_A, DOC_B = uuid.uuid4(), uuid.uuid4()
RUN_A = uuid.uuid4()
Conn = psycopg.Connection[Any]


@pytest.fixture(scope="module")
def conn(migrated: PostgresContainer) -> Iterator[Conn]:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES"
            " (%s, 'schema-a', 'UTC'), (%s, 'schema-b', 'UTC')",
            (ORG_A, ORG_B),
        )
        for employee, org in ((EMP_A, ORG_A), (EMP_A2, ORG_A), (EMP_B, ORG_B)):
            insert_employee(conn, employee, org)
        conn.execute(
            "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
            " invite_expires_at) VALUES (%s, %s, %s, 'n', 'hr', 'invited', now(), now())",
            (USER_A, ORG_A, f"u{USER_A.hex}@example.com"),
        )
        for doc, org, employee in ((DOC_A, ORG_A, EMP_A), (DOC_B, ORG_B, EMP_B)):
            conn.execute(
                "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type,"
                " storage_key, sha256, mime_type, size_bytes)"
                " VALUES (%s, %s, %s, %s, 'license', 'k', 'h', 'application/pdf', 1)",
                (doc, org, employee, USER_A),
            )
        conn.execute(
            "INSERT INTO verification_runs (id, org_id, document_id, thread_id, graph_version)"
            " VALUES (%s, %s, %s, %s, 'v1')",
            (RUN_A, ORG_A, DOC_A, f"verification:{RUN_A}"),
        )
        yield conn


def refused(conn: Conn, sql: str, *params: object) -> bool:
    try:
        conn.execute(sql, params)
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.CheckViolation):
        return True
    return False


CREDENTIAL = (
    "INSERT INTO credentials (id, org_id, employee_id, document_id, credential_type)"
    " VALUES (gen_random_uuid(), %s, %s, %s, 'rn_license')"
)


def test_credential_must_belong_to_its_documents_employee(conn: Conn) -> None:
    assert refused(conn, CREDENTIAL, ORG_A, EMP_A2, DOC_A)  # another employee's file
    assert refused(conn, CREDENTIAL, ORG_A, EMP_A, DOC_B)  # another org's file


def test_verification_rows_cannot_point_into_another_org(conn: Conn) -> None:
    run = (
        "INSERT INTO verification_runs (id, org_id, document_id, thread_id, graph_version)"
        " VALUES (gen_random_uuid(), %s, %s, gen_random_uuid()::text, 'v1')"
    )
    check = (
        "INSERT INTO verification_checks (id, run_id, org_id, check_name, source, result)"
        " VALUES (gen_random_uuid(), %s, %s, 'expiry', 'rules', 'pass')"
    )

    assert refused(conn, run, ORG_A, DOC_B)
    assert refused(conn, check, RUN_A, ORG_B)


def test_statuses_and_verdicts_are_limited_to_the_documented_values(conn: Conn) -> None:
    status = "UPDATE verification_runs SET status = %s WHERE id = %s"
    verdict = "UPDATE verification_runs SET verdict = %s WHERE id = %s"

    assert refused(conn, status, "done", RUN_A)
    assert refused(conn, verdict, "maybe", RUN_A)
    assert not refused(conn, verdict, "needs_review", RUN_A)
