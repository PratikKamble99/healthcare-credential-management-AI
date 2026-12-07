"""Employees API end to end on real Postgres (PRD F2, API_SPEC.md §3). Synthetic data only."""

import asyncio
import sys
import uuid
from collections.abc import Callable, Iterator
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
from tests.conftest import LogReader
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
HR, CO, NURSE, ADMIN, OUTSIDER = (uuid.uuid4() for _ in range(5))
NURSE_EMPLOYEE, OUTSIDE_EMPLOYEE = uuid.uuid4(), uuid.uuid4()
ISSUER = "http://localhost:8080/realms/test"  # matches the `settings` fixture
BASE = "/v1/employees"
PHONE = "+1 555-0100"  # 555-01xx: reserved for fiction


def superuser(container: PostgresContainer, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Emp Org', 'UTC'),"
            " (%s, 'Emp Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
        conn.execute(
            "INSERT INTO required_credentials (org_id, job_role, credential_type) VALUES"
            " (%s, 'Registered Nurse', 'rn_license'),"
            " (%s, 'Registered Nurse', 'bls_certification'),"
            " (%s, 'Other Org Role', 'other_license')",
            (ORG, ORG, OTHER_ORG),
        )
        insert_employee(conn, NURSE_EMPLOYEE, ORG)
        insert_employee(conn, OUTSIDE_EMPLOYEE, OTHER_ORG)
        people = [(HR, ORG, "hr", None), (CO, ORG, "compliance_officer", None),
                  (NURSE, ORG, "nurse", NURSE_EMPLOYEE), (ADMIN, ORG, "admin", None),
                  (OUTSIDER, OTHER_ORG, "hr", None)]  # fmt: skip
        for user_id, org, role, employee in people:
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, idp_issuer,"
                " idp_subject, employee_id, invited_at, invite_expires_at) VALUES (%s, %s, %s,"
                " 'Synthetic User', %s, 'active', %s, %s, %s, now(), now())",
                (user_id, org, f"{user_id.hex[:8]}@example.com", role, ISSUER, f"sub-{user_id}",
                 employee),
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


Api = Callable[..., Any]


@pytest.fixture
def as_user(client: TestClient) -> Callable[[uuid.UUID], Api]:
    def bind(user_id: uuid.UUID) -> Api:
        def call(method: str, path: str = "", *, key: str | None = None, **kwargs: Any) -> Any:
            token = client.app.state.idp.token(f"sub-{user_id}")  # type: ignore[attr-defined]
            headers = {"Authorization": f"Bearer {token}"}
            if key:
                headers["Idempotency-Key"] = key
            return client.request(method, BASE + path, headers=headers, **kwargs)

        return call

    return bind


@pytest.fixture
def hr(as_user: Callable[[uuid.UUID], Api]) -> Api:
    return as_user(HR)


def new_body(**extra: Any) -> dict[str, Any]:
    return {"first_name": "Test", "last_name": "Person", "job_role": "Registered Nurse",
            "email": f"{uuid.uuid4().hex[:10]}@example.com", **extra}  # fmt: skip


def created(hr: Api, **extra: Any) -> str:
    response = hr("POST", key=str(uuid.uuid4()), json=new_body(**extra))
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


# --- Create ----------------------------------------------------------------------------


def test_hr_creates_an_onboarding_employee_with_an_encrypted_phone(
    hr: Api, seeded: PostgresContainer
) -> None:
    response = hr("POST", key=str(uuid.uuid4()), json=new_body(phone=PHONE, npi="1234567893"))

    assert response.status_code == 201
    body = response.json()
    assert (body["status"], body["version"]) == ("onboarding", 1)
    [(phone_enc,)] = superuser(seeded, "SELECT phone_enc FROM employees WHERE id = %s", body["id"])
    assert PHONE.encode() not in phone_enc  # stored encrypted
    assert hr("GET", f"/{body['id']}").json()["employee"]["phone"] == PHONE
    [(detail,)] = superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'employee.create'"
        " AND resource_id = %s", body["id"],
    )  # fmt: skip
    assert detail == {"field_count": 6}  # a count only: no names, email or phone


def test_same_key_replays_and_a_different_body_conflicts(hr: Api) -> None:
    key, body = str(uuid.uuid4()), new_body()

    first, again = hr("POST", key=key, json=body), hr("POST", key=key, json=body)
    changed = hr("POST", key=key, json={**body, "first_name": "Other"})

    assert again.json() == first.json()
    assert changed.json()["code"] == "idempotency_mismatch"


def test_duplicate_email_in_the_org_is_a_conflict_in_any_case(hr: Api) -> None:
    body = new_body()
    created(hr, email=body["email"])

    response = hr("POST", key=str(uuid.uuid4()), json={**body, "email": body["email"].upper()})

    assert response.status_code == 409
    assert response.json()["code"] == "duplicate"


@pytest.mark.parametrize(
    "body",
    [{k: v for k, v in new_body().items() if k != "job_role"}, new_body(npi="12345"),
     new_body(phone="call me"), new_body(email="not-an-email"), new_body(org_id=str(OTHER_ORG))],
    ids=["missing-job-role", "bad-npi", "bad-phone", "bad-email", "org-from-body"],
)  # fmt: skip
def test_invalid_bodies_are_refused(hr: Api, body: dict[str, Any]) -> None:
    assert hr("POST", key=str(uuid.uuid4()), json=body).status_code == 422


# --- Read ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("caller", "target", "status"),
    [(HR, NURSE_EMPLOYEE, 200), (CO, NURSE_EMPLOYEE, 200), (NURSE, NURSE_EMPLOYEE, 200),
     (NURSE, "other", 404), (HR, OUTSIDE_EMPLOYEE, 404), (ADMIN, NURSE_EMPLOYEE, 403)],
    ids=["hr", "compliance-officer", "nurse-own", "nurse-other", "other-org", "admin"],
)  # fmt: skip
def test_who_can_read_an_employee(
    hr: Api, as_user: Callable[[uuid.UUID], Api], caller: uuid.UUID, target: Any, status: int
) -> None:
    target_id = created(hr) if target == "other" else target

    response = as_user(caller)("GET", f"/{target_id}")

    assert response.status_code == status
    if status == 200:  # this employee holds no credentials: all required are missing
        assert response.json()["credentials"] == []
        assert response.json()["missing_credentials"] == ["bls_certification", "rn_license"]


def test_job_role_without_requirements_has_nothing_missing(hr: Api) -> None:
    employee = created(hr, job_role="Porter")

    assert hr("GET", f"/{employee}").json()["missing_credentials"] == []


@pytest.mark.parametrize(
    ("caller", "job_role", "status"),
    [(HR, "Registered Nurse", 200), (CO, "Registered Nurse", 200), (HR, "Porter", 404),
     (HR, "Other Org Role", 404), (NURSE, "Registered Nurse", 403),
     (ADMIN, "Registered Nurse", 403)],
    ids=["hr", "compliance-officer", "none-required", "other-org", "nurse", "admin"],
)  # fmt: skip
def test_required_credentials_per_job_role(
    client: TestClient, caller: uuid.UUID, job_role: str, status: int
) -> None:
    token = client.app.state.idp.token(f"sub-{caller}")  # type: ignore[attr-defined]

    response = client.get(
        f"/v1/job-roles/{job_role}/required-credentials",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == status
    if status == 200:
        assert response.json() == {
            "items": [
                {"credential_type": "bls_certification", "registry_check": False},
                {"credential_type": "rn_license", "registry_check": False},
            ]
        }


def test_list_filters_and_pages_within_the_org(hr: Api) -> None:
    department = f"Ward {uuid.uuid4().hex[:6]}"
    for _ in range(3):
        created(hr, department=department)

    first = hr("GET", params={"department": department, "limit": 2}).json()
    second = hr("GET", params={"department": department, "cursor": first["next_cursor"]}).json()

    items = first["items"] + second["items"]
    assert (len(first["items"]), len(items), second["next_cursor"]) == (2, 3, None)
    assert items[0] == {"id": items[0]["id"], "name": "Test Person", "job_role": "Registered Nurse",
                        "department": department, "status": "onboarding",
                        "compliance_status": None}  # fmt: skip
    everyone = {item["id"] for item in hr("GET", params={"limit": 100}).json()["items"]}
    assert str(OUTSIDE_EMPLOYEE) not in everyone


def test_nurse_list_shows_only_their_own_record(as_user: Callable[[uuid.UUID], Api]) -> None:
    items = as_user(NURSE)("GET", params={"limit": 100}).json()["items"]

    assert [item["id"] for item in items] == [str(NURSE_EMPLOYEE)]


# --- Update ----------------------------------------------------------------------------


def test_update_changes_fields_bumps_the_version_and_audits_a_count(
    hr: Api, seeded: PostgresContainer
) -> None:
    employee = created(hr, phone=PHONE)

    change = {"status": "active", "phone": None, "department": "ICU", "version": 1}
    updated = hr("PATCH", f"/{employee}", json=change)
    stale = hr("PATCH", f"/{employee}", json={"department": "ER", "version": 1})

    assert updated.status_code == 200
    body = updated.json()
    assert (body["status"], body["phone"], body["department"], body["version"]) == (
        "active", None, "ICU", 2,
    )  # fmt: skip
    assert stale.json()["code"] == "version_conflict"
    assert superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'employee.update'"
        " AND resource_id = %s", employee,
    ) == [({"field_count": 3},)]  # fmt: skip


def test_update_without_real_changes_keeps_the_version(hr: Api) -> None:
    employee = created(hr, department="ICU")

    response = hr("PATCH", f"/{employee}", json={"department": "ICU", "version": 1})

    assert response.json()["version"] == 1


@pytest.mark.parametrize(
    "change", [{"first_name": None}, {"email": None}, {"status": "retired"}, {"phone": "x"}],
    ids=["clear-first-name", "clear-email", "unknown-status", "bad-phone"],
)  # fmt: skip
def test_invalid_updates_are_refused(hr: Api, change: dict[str, Any]) -> None:
    employee = created(hr)

    assert hr("PATCH", f"/{employee}", json={**change, "version": 1}).status_code == 422


def test_update_to_an_email_already_used_is_a_conflict(hr: Api) -> None:
    taken = new_body()["email"]
    created(hr, email=taken)
    employee = created(hr)

    response = hr("PATCH", f"/{employee}", json={"email": taken, "version": 1})

    assert response.json()["code"] == "duplicate"


@pytest.mark.parametrize("caller", [CO, NURSE, ADMIN], ids=["co", "nurse", "admin"])
def test_only_hr_writes(as_user: Callable[[uuid.UUID], Api], caller: uuid.UUID) -> None:
    api = as_user(caller)

    create = api("POST", key=str(uuid.uuid4()), json=new_body())
    update = api("PATCH", f"/{NURSE_EMPLOYEE}", json={"department": "X", "version": 1})

    assert (create.status_code, update.status_code) == (403, 403)


def test_other_orgs_employee_cannot_be_updated(hr: Api) -> None:
    response = hr("PATCH", f"/{OUTSIDE_EMPLOYEE}", json={"department": "X", "version": 1})

    assert response.status_code == 404


# --- No PHI in logs ----------------------------------------------------------------------


def test_names_emails_and_phones_never_reach_the_logs(
    hr: Api, capture_logs: Callable[[], LogReader]
) -> None:
    logs = capture_logs()
    body = new_body(first_name="Zebulon", last_name="Quixote", phone=PHONE)
    employee = created(hr, **{k: v for k, v in body.items() if k != "email"}, email=body["email"])
    hr("PATCH", f"/{employee}", json={"last_name": "Quill", "version": 1})
    hr("POST", key=str(uuid.uuid4()), json=body)  # duplicate: an error path

    lines = logs()
    assert [line for line in lines if line["event"] == "http.request"]  # logs were captured
    text = str(lines)
    for value in ("Zebulon", "Quixote", "Quill", PHONE, body["email"]):
        assert value not in text


# --- Admin employee directory (AUTH.md §2: name, job role, department only) ---------------


def directory(client: TestClient, user: uuid.UUID, **params: Any) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    return client.get(
        "/v1/admin/employee-directory", params=params,
        headers={"Authorization": f"Bearer {token}"},
    )  # fmt: skip


def test_admin_directory_shows_name_job_role_department_and_link_only(
    client: TestClient, hr: Api, seeded: PostgresContainer
) -> None:
    surname = f"Dir{uuid.uuid4().hex[:8]}"
    unlinked = created(hr, last_name=surname, department="ICU", phone=PHONE, npi="1234567893")
    linked = superuser(seeded, "SELECT last_name FROM employees WHERE id = %s", NURSE_EMPLOYEE)

    found = directory(client, ADMIN, q=surname).json()["items"]
    nurse = directory(client, ADMIN, q=linked[0][0]).json()["items"]

    assert found == [{"employee_id": unlinked, "name": f"Test {surname}",
                      "job_role": "Registered Nurse", "department": "ICU",
                      "linked_user_id": None}]  # fmt: skip
    assert {"employee_id": str(NURSE_EMPLOYEE), "linked_user_id": str(NURSE)}.items() <= next(
        item for item in nurse if item["employee_id"] == str(NURSE_EMPLOYEE)
    ).items()


def test_directory_unlinked_only_hides_linked_employees(client: TestClient) -> None:
    items = directory(client, ADMIN, q="Synthetic", unlinked_only=True).json()["items"]

    assert str(NURSE_EMPLOYEE) not in {item["employee_id"] for item in items}


def test_directory_matches_names_only_never_hidden_fields(client: TestClient, hr: Api) -> None:
    email = f"hidden{uuid.uuid4().hex[:8]}@example.com"
    created(hr, email=email)

    assert directory(client, ADMIN, q=email.split("@")[0]).json()["items"] == []
    assert directory(client, ADMIN, q="%").json()["items"] == []  # wildcards are literal


def test_directory_excludes_other_orgs_and_is_audited(
    client: TestClient, seeded: PostgresContainer
) -> None:
    items = directory(client, ADMIN, q="Synthetic").json()["items"]

    assert str(OUTSIDE_EMPLOYEE) not in {item["employee_id"] for item in items}
    [(detail,)] = superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'employee.directory'"
        " AND user_id = %s ORDER BY id DESC LIMIT 1", ADMIN,
    )  # fmt: skip
    assert detail == {"result_count": len(items)}


@pytest.mark.parametrize(
    ("caller", "params", "status"),
    [(HR, {"q": "x"}, 403), (CO, {"q": "x"}, 403), (NURSE, {"q": "x"}, 403),
     (ADMIN, {}, 422), (ADMIN, {"q": ""}, 422)],
    ids=["hr", "compliance-officer", "nurse", "admin-without-q", "admin-empty-q"],
)  # fmt: skip
def test_directory_refusals(
    client: TestClient, caller: uuid.UUID, params: dict[str, str], status: int
) -> None:
    assert directory(client, caller, **params).status_code == status


# --- Maintaining required credentials (Compliance Officer) ---------------------------------


def put_requirements(client: TestClient, user: uuid.UUID, job_role: str, items: Any) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    return client.put(
        f"/v1/job-roles/{job_role}/required-credentials", json={"items": items},
        headers={"Authorization": f"Bearer {token}"},
    )  # fmt: skip


def get_requirements(client: TestClient, job_role: str) -> Any:
    token = client.app.state.idp.token(f"sub-{CO}")  # type: ignore[attr-defined]
    return client.get(
        f"/v1/job-roles/{job_role}/required-credentials",
        headers={"Authorization": f"Bearer {token}"},
    )


def test_compliance_officer_replaces_a_job_roles_list_and_it_is_audited(
    client: TestClient, hr: Api, seeded: PostgresContainer
) -> None:
    role = f"Role {uuid.uuid4().hex[:6]}"
    employee = created(hr, job_role=role)
    put_requirements(client, CO, role, [{"credential_type": "a_license"}])

    response = put_requirements(client, CO, role, [
        {"credential_type": "c_cert"}, {"credential_type": "b_license", "registry_check": True},
    ])  # fmt: skip

    expected = {
        "items": [
            {"credential_type": "b_license", "registry_check": True},
            {"credential_type": "c_cert", "registry_check": False},
        ]
    }
    assert response.json() == expected
    assert get_requirements(client, role).json() == expected
    assert hr("GET", f"/{employee}").json()["missing_credentials"] == ["b_license", "c_cert"]
    assert superuser(
        seeded, "SELECT registry_check FROM required_credentials"
        " WHERE job_role = %s AND credential_type = 'b_license'", role,
    ) == [(True,)]  # fmt: skip
    trail = superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'required_credentials.update'"
        " AND resource_id = %s ORDER BY id", role,
    )  # fmt: skip
    assert [detail for (detail,) in trail] == [
        {"old_credential_types": [], "new_credential_types": ["a_license"]},
        {"old_credential_types": ["a_license"], "new_credential_types": ["b_license", "c_cert"]},
    ]


def list_job_roles(client: TestClient, user: uuid.UUID) -> Any:
    token = client.app.state.idp.token(f"sub-{user}")  # type: ignore[attr-defined]
    return client.get("/v1/job-roles", headers={"Authorization": f"Bearer {token}"})


def test_job_roles_come_from_employees_and_requirements_in_the_org(
    client: TestClient, hr: Api, seeded: PostgresContainer
) -> None:
    held, required, elsewhere = (f"Role {uuid.uuid4().hex[:6]}" for _ in range(3))
    created(hr, job_role=held)
    put_requirements(client, CO, required, [{"credential_type": "a"}, {"credential_type": "b"}])
    superuser(
        seeded, "INSERT INTO required_credentials (org_id, job_role, credential_type)"
        " VALUES (%s, %s, 'x')", OTHER_ORG, elsewhere,
    )  # fmt: skip

    response = list_job_roles(client, CO)

    roles = {item["job_role"]: item["requirement_count"] for item in response.json()["items"]}
    assert (roles[held], roles[required], roles["Registered Nurse"]) == (0, 2, 2)
    assert elsewhere not in roles
    names = [item["job_role"] for item in response.json()["items"]]
    assert names == sorted(names)


@pytest.mark.parametrize(
    ("caller", "status"), [(HR, 200), (NURSE, 403), (ADMIN, 403)], ids=["hr", "nurse", "admin"]
)
def test_job_roles_are_for_hr_and_compliance_officers(
    client: TestClient, caller: uuid.UUID, status: int
) -> None:
    assert list_job_roles(client, caller).status_code == status


def test_empty_list_removes_the_job_roles_requirements(client: TestClient) -> None:
    role = f"Role {uuid.uuid4().hex[:6]}"
    put_requirements(client, CO, role, [{"credential_type": "a_license"}])

    assert put_requirements(client, CO, role, []).json() == {"items": []}
    assert get_requirements(client, role).status_code == 404


def test_another_orgs_list_with_the_same_job_role_is_untouched(
    client: TestClient, seeded: PostgresContainer
) -> None:
    put_requirements(client, CO, "Other Org Role", [{"credential_type": "mine"}])

    assert superuser(
        seeded, "SELECT org_id, credential_type FROM required_credentials"
        " WHERE job_role = 'Other Org Role' ORDER BY credential_type",
    ) == [(ORG, "mine"), (OTHER_ORG, "other_license")]  # fmt: skip


@pytest.mark.parametrize(
    "items",
    [[{"credential_type": "x"}, {"credential_type": "x"}], [{"credential_type": "RN License"}],
     [{"credential_type": "x", "extra": 1}], [{"credential_type": f"t{n}"} for n in range(51)]],
    ids=["duplicate", "bad-type", "unknown-field", "too-many"],
)  # fmt: skip
def test_invalid_lists_are_refused(client: TestClient, items: Any) -> None:
    assert put_requirements(client, CO, "Registered Nurse", items).status_code == 422


@pytest.mark.parametrize("caller", [HR, NURSE, ADMIN], ids=["hr", "nurse", "admin"])
def test_only_compliance_officers_change_requirements(
    client: TestClient, caller: uuid.UUID
) -> None:
    response = put_requirements(client, caller, "Registered Nurse", [])

    assert response.status_code == 403
    assert get_requirements(client, "Registered Nurse").json()["items"] != []
