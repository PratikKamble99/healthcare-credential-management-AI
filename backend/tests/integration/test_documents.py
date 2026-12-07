"""Document upload end to end on real Postgres and local storage (SECURITY.md §Uploads).
Synthetic files only."""

import asyncio
import hashlib
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
HR, CO, NURSE, ADMIN = (uuid.uuid4() for _ in range(4))
EMPLOYEE, OUTSIDE_EMPLOYEE = uuid.uuid4(), uuid.uuid4()
ISSUER = "http://localhost:8080/realms/test"  # matches the `settings` fixture
PDF = b"%PDF-1.7\n% synthetic test document\n"
LIMIT = 4096  # small upload limit for these tests


def superuser(container: PostgresContainer, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Doc Org', 'UTC'),"
            " (%s, 'Doc Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
        insert_employee(conn, EMPLOYEE, ORG)
        insert_employee(conn, OUTSIDE_EMPLOYEE, OTHER_ORG)
        people = [(HR, "hr", None), (CO, "compliance_officer", None),
                  (NURSE, "nurse", EMPLOYEE), (ADMIN, "admin", None)]  # fmt: skip
        for user_id, role, employee in people:
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, idp_issuer,"
                " idp_subject, employee_id, invited_at, invite_expires_at) VALUES (%s, %s, %s,"
                " 'Synthetic User', %s, 'active', %s, %s, %s, now(), now())",
                (user_id, ORG, f"{user_id.hex[:8]}@example.com", role, ISSUER, f"sub-{user_id}",
                 employee),
            )  # fmt: skip
    return migrated


@pytest.fixture
def client(settings: Settings, seeded: PostgresContainer, tmp_path: Path) -> Iterator[TestClient]:
    app_settings = settings.model_copy(update={
        "database_url": SecretStr(url_for(seeded, APP_LOGIN)),
        "storage_local_path": tmp_path, "upload_max_bytes": LIMIT,
    })  # fmt: skip
    idp = FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    app.state.idp = idp
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


Upload = Callable[..., Any]


@pytest.fixture
def upload(client: TestClient) -> Upload:
    def send(
        data: bytes = PDF, *, user: uuid.UUID = HR, employee: uuid.UUID = EMPLOYEE,
        doc_type: str = "rn_license", key: str | None = None, **kwargs: Any,
    ) -> Any:  # fmt: skip
        token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
        headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": key or str(uuid.uuid4())}
        files = {"file": ("anything.pdf", data, "application/pdf")}  # name/type are ignored
        return client.post(
            f"/v1/employees/{employee}/documents", headers=headers,
            data={"doc_type": doc_type}, files=files, **kwargs,
        )  # fmt: skip

    return send


def unique_pdf() -> bytes:
    return PDF + uuid.uuid4().hex.encode()


def test_hr_upload_stores_the_file_and_records_it(
    upload: Upload, seeded: PostgresContainer, tmp_path: Path
) -> None:
    data = unique_pdf()

    response = upload(data)

    assert response.status_code == 202
    body = response.json()
    assert (body["run_id"], body["status"]) == (None, "stored")
    [(key, sha, mime, size, uploader, doc_type)] = superuser(
        seeded, "SELECT storage_key, sha256, mime_type, size_bytes, uploaded_by, doc_type"
        " FROM documents WHERE id = %s", body["document_id"],
    )  # fmt: skip
    assert (mime, size, uploader, doc_type) == ("application/pdf", len(data), HR, "rn_license")
    assert key.startswith(f"{ORG}/")
    assert "anything" not in key  # a random key, never the file name
    assert (tmp_path / key).read_bytes() == data
    assert len(sha) == 64
    assert superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'document.upload'"
        " AND resource_id = %s", body["document_id"],
    ) == [({"byte_count": len(data)},)]  # fmt: skip


def test_same_file_for_the_same_employee_is_linked_not_stored_twice(
    upload: Upload, seeded: PostgresContainer
) -> None:
    data = unique_pdf()

    first, second = upload(data), upload(data)

    assert first.json()["document_id"] == second.json()["document_id"]
    assert superuser(
        seeded, "SELECT count(*) FROM documents WHERE id = %s", first.json()["document_id"]
    ) == [(1,)]


def test_same_key_replays_and_a_different_file_with_it_conflicts(upload: Upload) -> None:
    key = str(uuid.uuid4())

    first = upload(unique_pdf(), key=key)
    again = upload(PDF + b"other", key=key)

    assert first.status_code == 202
    assert again.json()["code"] == "idempotency_mismatch"


@pytest.mark.parametrize(
    "data",
    [b"<html><script>alert(1)</script></html>", b"MZ\x90\x00 an executable", b"plain text"],
    ids=["html", "executable", "text"],
)  # fmt: skip
def test_file_type_comes_from_the_bytes_not_the_name_or_header(upload: Upload, data: bytes) -> None:
    response = upload(data)  # sent as "anything.pdf", application/pdf

    assert response.status_code == 415
    assert response.json()["code"] == "file_type_not_allowed"


def test_file_over_the_limit_is_refused(upload: Upload) -> None:
    just_over = PDF + b"x" * (LIMIT + 1 - len(PDF))

    assert upload(PDF + b"x" * (LIMIT - len(PDF))).status_code == 202  # exactly the limit
    assert upload(just_over).json()["code"] == "file_too_large"


def test_huge_body_is_refused_before_it_is_read(upload: Upload) -> None:
    response = upload(PDF + b"x" * (LIMIT + 128 * 1024))

    assert response.status_code == 413


@pytest.mark.parametrize("doc_type", ["", "RN License", "../etc", "x" * 65])
def test_invalid_doc_type_is_refused(upload: Upload, doc_type: str) -> None:
    assert upload(doc_type=doc_type).status_code == 422


def test_flagged_file_is_rejected_and_not_stored(
    client: TestClient, upload: Upload, tmp_path: Path
) -> None:
    class Rejecting:
        async def is_clean(self, data: bytes) -> bool:
            return False

    client.app.state.scanner = Rejecting()  # type: ignore[attr-defined]

    response = upload(unique_pdf())

    assert response.json()["code"] == "file_rejected"
    assert list(tmp_path.iterdir()) == []


def test_storage_outage_is_503_and_leaves_no_row(
    client: TestClient, upload: Upload, seeded: PostgresContainer
) -> None:
    class Down:
        async def put(self, key: str, data: bytes, content_type: str) -> None:
            raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE)

    client.app.state.storage = Down()  # type: ignore[attr-defined]
    data = unique_pdf()

    response = upload(data)

    assert response.status_code == 503
    sha = hashlib.sha256(data).hexdigest()
    assert superuser(seeded, "SELECT count(*) FROM documents WHERE sha256 = %s", sha) == [(0,)]


@pytest.mark.parametrize(
    ("user", "employee", "status"),
    [(HR, OUTSIDE_EMPLOYEE, 404), (HR, uuid.UUID(int=1), 404), (CO, EMPLOYEE, 403),
     (NURSE, EMPLOYEE, 403), (ADMIN, EMPLOYEE, 403)],
    ids=["other-org-employee", "missing-employee", "compliance-officer", "nurse", "admin"],
)  # fmt: skip
def test_only_hr_uploads_for_employees_in_their_org(
    upload: Upload, user: uuid.UUID, employee: uuid.UUID, status: int
) -> None:
    assert upload(unique_pdf(), user=user, employee=employee).status_code == status


# --- Preview -----------------------------------------------------------------------------


def preview(client: TestClient, user: uuid.UUID, document_id: str) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    return client.get(
        f"/v1/documents/{document_id}/preview", headers={"Authorization": f"Bearer {token}"}
    )


def other_employee_document(container: PostgresContainer, org: uuid.UUID) -> str:
    employee, document = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        insert_employee(conn, employee, org)
        conn.execute(
            "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
            " sha256, mime_type, size_bytes) VALUES (%s, %s, %s, %s, 'rn_license', %s, 'h',"
            " 'application/pdf', 1)",
            (document, org, employee, HR, f"{org}/{uuid.uuid4().hex}"),
        )
    return str(document)


@pytest.mark.parametrize("user", [HR, CO, NURSE], ids=["hr", "compliance-officer", "nurse-own"])
def test_preview_returns_the_file_with_safe_headers_and_is_audited(
    client: TestClient, upload: Upload, seeded: PostgresContainer, user: uuid.UUID
) -> None:
    data = unique_pdf()
    document = upload(data).json()["document_id"]  # EMPLOYEE is the nurse's own employee

    response = preview(client, user, document)

    assert response.status_code == 200
    assert response.content == data
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert response.headers["content-disposition"] == 'inline; filename="document.pdf"'
    assert superuser(
        seeded, "SELECT user_id FROM audit_log WHERE action = 'document.preview'"
        " AND resource_id = %s", document,
    ) == [(user,)]  # fmt: skip


@pytest.mark.parametrize(
    ("user", "whose", "status"),
    [(NURSE, "other-employee", 404), (HR, "other-org", 404), (HR, "missing", 404),
     (ADMIN, "own-org", 403)],
    ids=["nurse-other-employee", "other-org", "missing", "admin"],
)  # fmt: skip
def test_preview_refusals(
    client: TestClient, upload: Upload, seeded: PostgresContainer, user: uuid.UUID,
    whose: str, status: int,
) -> None:  # fmt: skip
    if whose == "own-org":
        document = upload(unique_pdf()).json()["document_id"]
    elif whose == "missing":
        document = str(uuid.uuid4())
    else:
        document = other_employee_document(seeded, ORG if whose == "other-employee" else OTHER_ORG)

    response = preview(client, user, document)

    assert response.status_code == status
    assert superuser(
        seeded, "SELECT count(*) FROM audit_log WHERE action = 'document.preview'"
        " AND resource_id = %s", document,
    ) == [(0,)]  # fmt: skip


def test_preview_storage_outage_is_503_and_not_audited(
    client: TestClient, upload: Upload, seeded: PostgresContainer
) -> None:
    document = upload(unique_pdf()).json()["document_id"]

    class Down:
        async def get(self, key: str) -> bytes:
            raise AppError(ErrorCode.DEPENDENCY_UNAVAILABLE)

    client.app.state.storage = Down()  # type: ignore[attr-defined]

    assert preview(client, HR, document).status_code == 503
    assert superuser(
        seeded, "SELECT count(*) FROM audit_log WHERE action = 'document.preview'"
        " AND resource_id = %s", document,
    ) == [(0,)]  # fmt: skip
