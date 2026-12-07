"""Approvals service and API end to end on real Postgres (T5.2, API_SPEC.md §5).
Items are created through `create_approval` as the graphs will. Synthetic data only."""

import asyncio
import json
import sys
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.approvals.service import create_approval, decided_edits
from app.core.config import Settings
from app.core.crypto import FieldCipher
from app.core.db import Database, RlsContext
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG = uuid.uuid4()
HR, CO, NURSE, ADMIN = (uuid.uuid4() for _ in range(4))
EMPLOYEE, DOCUMENT, RUN = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
ISSUER = "http://localhost:8080/realms/test"  # matches the `settings` fixture
PAYLOAD = {"extraction": {"holder_name": "Demo Nurse"}, "low_fields": ["expiry_date"],
           "field_confidence": {"expiry_date": 0.4}}  # fmt: skip
LOW = ["approve", "edit", "reject"]
FAILED = ["confirm_fail", "override_pass", "request_reupload"]


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Appr Org', 'UTC')",
            (ORG,),
        )
        insert_employee(conn, EMPLOYEE, ORG)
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
        conn.execute(
            "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
            " sha256, mime_type, size_bytes) VALUES (%s, %s, %s, %s, 'license', 'k', 'h',"
            " 'application/pdf', 1)",
            (DOCUMENT, ORG, EMPLOYEE, HR),
        )
        conn.execute(
            "INSERT INTO verification_runs (id, org_id, document_id, thread_id, graph_version,"
            " status) VALUES (%s, %s, %s, %s, 'v1', 'awaiting_review')",
            (RUN, ORG, DOCUMENT, f"verification:{RUN}"),
        )
        conn.execute(
            "INSERT INTO verification_checks (id, run_id, org_id, check_name, source, result,"
            " detail) VALUES (gen_random_uuid(), %s, %s, 'expiry', 'rules', 'warn',"
            " '{\"days_left\": 20}')",
            (RUN, ORG),
        )
    return migrated


@pytest.fixture
def app_settings(settings: Settings, seeded: PostgresContainer) -> Settings:
    return settings.model_copy(update={"database_url": SecretStr(url_for(seeded, APP_LOGIN))})


@pytest.fixture
def client(app_settings: Settings) -> Iterator[TestClient]:
    idp = FakeIdp(app_settings.oidc_issuer_url, app_settings.oidc_audience)
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    app.state.idp = idp
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


def run_async(coro: Any) -> Any:
    return asyncio.run(coro, loop_factory=asyncio.SelectorEventLoop)


def create(settings: Settings, kind: str = "low_confidence", role: str = "hr",
           actions: list[str] | None = None, step: str | None = None,
           expires_at: datetime | None = None) -> uuid.UUID:  # fmt: skip
    async def go() -> uuid.UUID:
        db = Database(settings)
        try:
            async with db.unit_of_work(RlsContext(ORG, "system")) as session:
                return await create_approval(
                    session, org_id=ORG, thread_id=f"verification:{RUN}", kind=kind,
                    step=step or str(uuid.uuid4()), required_role=role,
                    allowed_actions=actions or (LOW if kind == "low_confidence" else FAILED),
                    payload=PAYLOAD, run_id=RUN, expires_at=expires_at,
                )  # fmt: skip
        finally:
            await db.dispose()

    approval_id: uuid.UUID = run_async(go())
    return approval_id


def call(client: TestClient, user: uuid.UUID, method: str, path: str, **kw: Any) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": kw.pop("key", None)
               or str(uuid.uuid4())}  # fmt: skip
    return client.request(method, path, headers=headers, **kw)


def decide(client: TestClient, user: uuid.UUID, approval: uuid.UUID, **body: Any) -> Any:
    return call(client, user, "POST", f"/v1/approvals/{approval}/decision", json=body)


def stored(seeded: PostgresContainer, approval: uuid.UUID) -> Any:
    with psycopg.connect(seeded.get_connection_url()) as conn:
        return conn.execute(
            "SELECT status, decided_by, decision, comment FROM approvals WHERE id = %s",
            (approval,),
        ).fetchone()


def test_create_is_an_upsert_and_checks_the_actions(app_settings: Settings) -> None:
    first = create(app_settings, step="once")

    assert create(app_settings, step="once") == first
    with pytest.raises(ValueError, match="allowed actions"):
        create(app_settings, actions=["sign"])


def test_each_role_lists_only_its_own_items(client: TestClient, app_settings: Settings) -> None:
    hr_item = create(app_settings)
    co_item = create(app_settings, "failed_verification", "compliance_officer")

    hr_ids = [i["id"] for i in call(client, HR, "GET", "/v1/approvals?limit=100").json()["items"]]
    co_ids = [i["id"] for i in call(client, CO, "GET", "/v1/approvals?limit=100").json()["items"]]

    assert (str(hr_item) in hr_ids, str(co_item) in hr_ids) == (True, False)
    assert (str(co_item) in co_ids, str(hr_item) in co_ids) == (True, False)
    item = next(i for i in call(client, HR, "GET", "/v1/approvals?limit=100").json()["items"]
                if i["id"] == str(hr_item))  # fmt: skip
    assert item["subject"] == {"run_id": str(RUN), "report_id": None,
                               "employee_name": "Synthetic Employee"}  # fmt: skip


def test_list_pages_and_filters(client: TestClient, app_settings: Settings) -> None:
    for _ in range(2):
        create(app_settings)

    first = call(client, HR, "GET", "/v1/approvals?limit=1").json()
    second = call(client, HR, "GET", f"/v1/approvals?limit=1&cursor={first['next_cursor']}")

    assert first["next_cursor"]
    assert second.json()["items"][0]["id"] != first["items"][0]["id"]
    none = call(client, HR, "GET", "/v1/approvals?kind=report_signoff").json()
    assert none["items"] == []


@pytest.mark.parametrize("user", [NURSE, ADMIN])
def test_nurses_and_admins_have_no_review_queue(client: TestClient, user: uuid.UUID) -> None:
    assert call(client, user, "GET", "/v1/approvals").status_code == 403


def test_detail_shows_the_run_checks_and_payload(
    client: TestClient, app_settings: Settings
) -> None:
    approval = create(app_settings)

    body = call(client, HR, "GET", f"/v1/approvals/{approval}").json()

    assert (body["kind"], body["status"], body["allowed_actions"]) == ("low_confidence",
                                                                      "pending", LOW)  # fmt: skip
    assert (body["run_id"], body["document_id"]) == (str(RUN), str(DOCUMENT))
    assert body["checks"] == [{"check_name": "expiry", "source": "rules", "result": "warn",
                               "detail": {"days_left": 20}}]  # fmt: skip
    assert (body["extraction"], body["low_fields"]) == (PAYLOAD["extraction"], ["expiry_date"])
    assert call(client, CO, "GET", f"/v1/approvals/{approval}").status_code == 404


def test_first_decision_wins_and_a_retry_replays(
    client: TestClient, app_settings: Settings, seeded: PostgresContainer
) -> None:
    approval = create(app_settings)
    path = f"/v1/approvals/{approval}/decision"

    first = call(client, HR, "POST", path, json={"action": "approve"}, key="k-first")
    replay = call(client, HR, "POST", path, json={"action": "approve"}, key="k-first")
    second = decide(client, HR, approval, action="reject", comment="late")

    assert first.status_code == 200
    assert first.json() == {"approval_status": "approved", "subject_status": "awaiting_review"}
    assert replay.json() == first.json()
    assert (second.status_code, second.json()["code"]) == (409, "approval_already_decided")
    status, decided_by, decision, _ = stored(seeded, approval)
    assert (status, decided_by, decision) == ("approved", HR, {"action": "approve"})


@pytest.mark.parametrize(
    ("body", "code"),
    [({"action": "reject"}, "comment_required"),
     ({"action": "reject", "comment": "  "}, "comment_required"),
     ({"action": "confirm_fail"}, "action_not_allowed"),
     ({"action": "edit"}, "validation_failed"),  # nothing edited
     ({"action": "edit", "edits": {"phone": "x"}}, "validation_failed"),  # not a field
     ({"action": "approve", "edits": {"expiry_date": "2030-01-01"}}, "validation_failed")],
    ids=["no-comment", "blank-comment", "other-kinds-action", "empty-edit", "unknown-field",
         "edits-without-edit"],
)  # fmt: skip
def test_invalid_decisions_are_refused(
    client: TestClient, app_settings: Settings, body: dict[str, Any], code: str
) -> None:
    response = decide(client, HR, create(app_settings), **body)

    assert (response.status_code, response.json()["code"]) == (422, code)


def test_edits_are_stored_encrypted(
    client: TestClient, app_settings: Settings, seeded: PostgresContainer
) -> None:
    approval = create(app_settings)
    edits = {"license_number": "RN-PRIVATE-0001", "expiry_date": "2030-01-31"}

    response = decide(client, HR, approval, action="edit", edits=edits)

    assert response.json()["approval_status"] == "edited"
    _, _, decision, _ = stored(seeded, approval)
    assert decision["edited_fields"] == ["expiry_date", "license_number"]
    assert "RN-PRIVATE-0001" not in json.dumps(decision)
    cipher = FieldCipher.from_settings(app_settings)
    assert run_async(decided_edits(cipher, ORG, approval, decision)) == edits


def test_compliance_override_needs_a_comment(
    client: TestClient, app_settings: Settings, seeded: PostgresContainer
) -> None:
    approval = create(app_settings, "failed_verification", "compliance_officer")

    assert decide(client, CO, approval, action="override_pass").status_code == 422
    assert decide(client, HR, approval, action="override_pass", comment="x").status_code == 404
    response = decide(client, CO, approval, action="override_pass", comment="Registry lag")

    assert response.json()["approval_status"] == "approved"
    assert stored(seeded, approval)[3] == "Registry lag"


def test_an_expired_item_cannot_be_decided(client: TestClient, app_settings: Settings) -> None:
    approval = create(app_settings, expires_at=datetime.now(UTC) - timedelta(minutes=1))

    response = decide(client, HR, approval, action="approve")

    assert (response.status_code, response.json()["code"]) == (409, "approval_already_decided")


def test_decisions_are_audited_without_values(
    client: TestClient, app_settings: Settings, seeded: PostgresContainer
) -> None:
    approval = create(app_settings)
    decide(client, HR, approval, action="edit", edits={"holder_name": "Demo Nurse"})

    with psycopg.connect(seeded.get_connection_url()) as conn:
        [(detail,)] = conn.execute(
            "SELECT detail FROM audit_log WHERE action = 'approval.decide' AND resource_id = %s",
            (str(approval),),
        ).fetchall()
    assert detail == {"approval_kind": "low_confidence", "action": "edit", "field_count": 1}
