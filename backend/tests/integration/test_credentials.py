"""Credential lists end to end on real Postgres (T2.7, API_SPEC.md §3): the nurse's own
`GET /v1/me/credentials`, and the credentials and missing list on an employee's record.
Synthetic data only. Credentials are inserted directly; the pipeline that writes them is M4."""

import asyncio
import sys
import uuid
from collections.abc import Iterator
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
HR, CO, NURSE, ADMIN = (uuid.uuid4() for _ in range(4))
NURSE_EMPLOYEE, COLLEAGUE, OUTSIDE_EMPLOYEE = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
ISSUER = "http://localhost:8080/realms/test"  # matches the `settings` fixture

# (employee, org, credential_type, status, expiry in days from today or None)
CREDENTIALS = [
    (NURSE_EMPLOYEE, ORG, "rn_license", "verified", 30),  # held
    (NURSE_EMPLOYEE, ORG, "bls_certification", "verified", -5),  # past expiry: missing
    (NURSE_EMPLOYEE, ORG, "acls_certification", "pending", None),
    (COLLEAGUE, ORG, "rn_license", "verified", 10),  # someone else's
    (OUTSIDE_EMPLOYEE, OTHER_ORG, "rn_license", "verified", 10),  # another org's
]


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Cred Org', 'UTC'),"
            " (%s, 'Cred Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
        conn.execute(
            "INSERT INTO required_credentials (org_id, job_role, credential_type) VALUES"
            " (%s, 'Registered Nurse', 'rn_license'),"
            " (%s, 'Registered Nurse', 'bls_certification')",
            (ORG, ORG),
        )
        for staff, org in ((NURSE_EMPLOYEE, ORG), (COLLEAGUE, ORG), (OUTSIDE_EMPLOYEE, OTHER_ORG)):
            insert_employee(conn, staff, org)
        people = [(HR, "hr", None), (CO, "compliance_officer", None),
                  (NURSE, "nurse", NURSE_EMPLOYEE), (ADMIN, "admin", None)]  # fmt: skip
        for user_id, role, employee in people:
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, idp_issuer,"
                " idp_subject, employee_id, invited_at, invite_expires_at) VALUES (%s, %s, %s,"
                " 'Synthetic User', %s, 'active', %s, %s, %s, now(), now())",
                (user_id, ORG, f"{user_id.hex[:8]}@example.com", role, ISSUER, f"sub-{user_id}",
                 employee),
            )  # fmt: skip
        for holder, org, credential_type, status, days in CREDENTIALS:
            document = uuid.uuid4()
            conn.execute(
                "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type,"
                " storage_key, sha256, mime_type, size_bytes)"
                " VALUES (%s, %s, %s, %s, 'license', 'k', 'h', 'application/pdf', 1)",
                (document, org, holder, HR),
            )
            conn.execute(
                "INSERT INTO credentials (id, org_id, employee_id, document_id, credential_type,"
                " issuing_state, status, expiry_date) VALUES (gen_random_uuid(), %s, %s, %s, %s,"
                " 'CA', %s, current_date + CAST(%s AS integer))",
                (org, holder, document, credential_type, status, days),
            )  # fmt: skip
    return migrated


@pytest.fixture
def client(settings: Settings, seeded: PostgresContainer) -> Iterator[TestClient]:
    app_settings = settings.model_copy(
        update={"database_url": SecretStr(url_for(seeded, APP_LOGIN))}
    )
    idp = FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    app.state.idp = idp
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


def get(client: TestClient, user: uuid.UUID, path: str) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    return client.get(path, headers={"Authorization": f"Bearer {token}"})


def summary(items: list[dict[str, Any]]) -> list[tuple[str, str, int | None]]:
    return [(i["credential_type"], i["status"], i["days_to_expiry"]) for i in items]


NURSE_LIST = [  # soonest expiry first, no expiry date last
    ("bls_certification", "verified", -5),
    ("rn_license", "verified", 30),
    ("acls_certification", "pending", None),
]


def test_nurse_sees_only_their_own_credentials_soonest_expiry_first(client: TestClient) -> None:
    response = get(client, NURSE, "/v1/me/credentials")

    assert response.status_code == 200
    items = response.json()["items"]
    assert summary(items) == NURSE_LIST
    assert set(items[0]) == {"credential_id", "credential_type", "issuing_state",
                             "expiry_date", "status", "days_to_expiry"}  # fmt: skip


@pytest.mark.parametrize("caller", [HR, CO, ADMIN], ids=["hr", "co", "admin"])
def test_only_nurses_have_a_credentials_list_of_their_own(
    client: TestClient, caller: uuid.UUID
) -> None:
    assert get(client, caller, "/v1/me/credentials").status_code == 403


@pytest.mark.parametrize("caller", [HR, CO, NURSE], ids=["hr", "co", "nurse-own"])
def test_employee_record_lists_credentials_and_counts_only_valid_verified_ones_as_held(
    client: TestClient, caller: uuid.UUID
) -> None:
    body = get(client, caller, f"/v1/employees/{NURSE_EMPLOYEE}").json()

    assert summary(body["credentials"]) == NURSE_LIST
    # rn_license is verified and current; bls_certification is verified but past expiry.
    assert body["missing_credentials"] == ["bls_certification"]


def test_colleagues_record_shows_only_their_credentials(client: TestClient) -> None:
    body = get(client, HR, f"/v1/employees/{COLLEAGUE}").json()

    assert summary(body["credentials"]) == [("rn_license", "verified", 10)]
    assert body["missing_credentials"] == ["bls_certification"]
