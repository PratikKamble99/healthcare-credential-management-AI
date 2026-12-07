"""Counts behind the internal checks (T4.8), run as `system` under RLS. Synthetic rows."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.crypto import license_hash
from app.core.db import Database, RlsContext
from app.verification.internal import InternalCounts, internal_counts
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

pytestmark = pytest.mark.asyncio

ORG_A, ORG_B = uuid.uuid4(), uuid.uuid4()
SUBJECT, HOLDER, REJECTED_HOLDER, OTHER_ORG = (uuid.uuid4() for _ in range(4))
CLEAN = uuid.uuid4()  # an employee with no history
UPLOADER = uuid.uuid4()
CURRENT_RUN = uuid.uuid4()
SHARED = license_hash(b"k" * 32, ORG_A, "CA", "RN-SHARED-0001")  # synthetic
UNIQUE = license_hash(b"k" * 32, ORG_A, "CA", "RN-UNIQUE-0001")


def document(conn: psycopg.Connection[Any], org: uuid.UUID, employee: uuid.UUID) -> uuid.UUID:
    doc = uuid.uuid4()
    conn.execute(
        "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
        " sha256, mime_type, size_bytes) VALUES (%s, %s, %s, %s, 'license', 'k', 'h',"
        " 'application/pdf', 1)",
        (doc, org, employee, UPLOADER),
    )
    return doc


def credential(
    conn: psycopg.Connection[Any], org: uuid.UUID, employee: uuid.UUID, hash_: bytes,
    status: str = "verified",
) -> None:  # fmt: skip
    conn.execute(
        "INSERT INTO credentials (id, org_id, employee_id, document_id, credential_type,"
        " license_number_hash, status) VALUES (gen_random_uuid(), %s, %s, %s, 'rn_license',"
        " %s, %s)",
        (org, employee, document(conn, org, employee), hash_, status),
    )


def run(conn: psycopg.Connection[Any], org: uuid.UUID, employee: uuid.UUID,
        verdict: str | None, run_id: uuid.UUID | None = None) -> None:  # fmt: skip
    run_id = run_id or uuid.uuid4()
    conn.execute(
        "INSERT INTO verification_runs (id, org_id, document_id, thread_id, graph_version,"
        " verdict) VALUES (%s, %s, %s, %s, 'v1', %s)",
        (run_id, org, document(conn, org, employee), f"verification:{run_id}", verdict),
    )


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES"
            " (%s, 'internal-a', 'UTC'), (%s, 'internal-b', 'UTC')",
            (ORG_A, ORG_B),
        )
        for employee, org in ((SUBJECT, ORG_A), (HOLDER, ORG_A), (REJECTED_HOLDER, ORG_A),
                              (CLEAN, ORG_A), (OTHER_ORG, ORG_B)):  # fmt: skip
            insert_employee(conn, employee, org)
        conn.execute(
            "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
            " invite_expires_at) VALUES (%s, %s, %s, 'n', 'hr', 'invited', now(), now())",
            (UPLOADER, ORG_A, f"u{UPLOADER.hex}@example.com"),
        )
        credential(conn, ORG_A, SUBJECT, SHARED)  # the subject's own copy never counts
        credential(conn, ORG_A, HOLDER, SHARED)
        credential(conn, ORG_A, HOLDER, SHARED)  # same holder twice = one employee
        credential(conn, ORG_A, REJECTED_HOLDER, SHARED, status="rejected")
        credential(conn, ORG_B, OTHER_ORG, SHARED)  # other org: hidden by RLS
        for verdict in ("fail", "fail", "rejected", "pass", None):
            run(conn, ORG_A, SUBJECT, verdict)
        run(conn, ORG_A, SUBJECT, "fail", CURRENT_RUN)  # the run being checked
        run(conn, ORG_B, OTHER_ORG, "fail")
    return migrated


@pytest_asyncio.fixture
async def db(db_settings: Settings, seeded: PostgresContainer) -> AsyncIterator[Database]:
    url = SecretStr(url_for(seeded, APP_LOGIN))
    database = Database(db_settings.model_copy(update={"database_url": url}))
    yield database
    await database.dispose()


async def counts(db: Database, employee: uuid.UUID, hash_: bytes | None) -> InternalCounts:
    async with db.unit_of_work(RlsContext(ORG_A, "system")) as session:
        return await internal_counts(
            session, employee_id=employee, run_id=CURRENT_RUN, license_hash=hash_
        )


@pytest.mark.parametrize(
    ("employee", "hash_", "expected"),
    [(SUBJECT, SHARED, InternalCounts(1, 2)),  # HOLDER only; two earlier fails
     (SUBJECT, UNIQUE, InternalCounts(0, 2)),
     (SUBJECT, None, InternalCounts(None, 2)),
     (CLEAN, SHARED, InternalCounts(2, 0))],  # SUBJECT and HOLDER hold it
    ids=["shared-license", "unique-license", "no-license", "clean-employee"],
)  # fmt: skip
async def test_internal_counts(
    db: Database, employee: uuid.UUID, hash_: bytes | None, expected: InternalCounts
) -> None:
    assert await counts(db, employee, hash_) == expected
