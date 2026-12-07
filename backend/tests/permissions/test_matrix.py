"""Permission matrix (AUTH.md §6): every route, role and own/other/other-org, generated from
the app's route table and the authz POLICY. Runs the real app on real Postgres.

Adding a route:
- It must declare exactly one action through `RequireAction`, or be listed in PUBLIC.
- It must appear in docs/API_SPEC.md.
- A non-GET route needs a valid request body in REQUEST_BODIES.
- A route with a path parameter needs a fixture in RECORDS that creates the record for
  each relation and returns its ID (the matrix then checks own/other/other-org).
"""

import asyncio
import re
import sys
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, Literal, get_args

import httpx
import psycopg
import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.authz.domain import POLICY, Action, Scope
from app.authz.router import RequireAction
from app.core.config import REPO_ROOT, Settings
from app.identity.domain import Role
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.conftest import make_settings
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

PUBLIC = {("GET", "/v1/health")}
REQUEST_BODIES: dict[tuple[str, str], dict[str, Any] | None] = {
    ("POST", "/v1/employees"): {
        "first_name": "Matrix", "last_name": "Employee", "email": "matrix-employee@example.com",
        "job_role": "Registered Nurse",
    },
    ("PATCH", "/v1/employees/{employee_id}"): {"department": "Matrix Ward", "version": 1},
    ("PUT", "/v1/job-roles/{job_role}/required-credentials"): {
        "items": [{"credential_type": "matrix_license", "registry_check": True}],
    },
    ("POST", "/v1/admin/users"): {
        "email": "matrix-invite@example.com", "display_name": "Matrix Invite", "role": "hr",
    },
    ("PATCH", "/v1/admin/users/{user_id}"): {"display_name": "Matrix Renamed", "version": 1},
    ("POST", "/v1/admin/users/{user_id}/deactivate"): {"reason": "matrix"},
    ("POST", "/v1/admin/users/{user_id}/reactivate"): None,
    ("POST", "/v1/admin/users/{user_id}/resend-invite"): None,
    # HR's items offer `approve`; a Compliance Officer's do not (422 after the access checks).
    ("POST", "/v1/approvals/{approval_id}/decision"): {"action": "approve"},
}  # fmt: skip
# Upload routes: (form fields, files). A synthetic, minimal PDF.
MULTIPART: dict[tuple[str, str], tuple[dict[str, str], dict[str, Any]]] = {
    ("POST", "/v1/employees/{employee_id}/documents"): (
        {"doc_type": "rn_license"},
        {"file": ("matrix.pdf", b"%PDF-1.7 matrix", "application/pdf")},
    ),
}
# Required query parameters, so allowed cases reach the service instead of stopping at 422.
QUERY: dict[tuple[str, str], dict[str, str]] = {
    ("GET", "/v1/admin/employee-directory"): {"q": "Synthetic"},
}
# Routes whose path names something (not a record ID) that a write creates in the caller's
# org, e.g. a job role's required credentials.
NAMED_IN_OWN_ORG = {("PUT", "/v1/job-roles/{job_role}/required-credentials")}
Relation = Literal["own", "other", "other_org"]

ROLES: tuple[Role, ...] = get_args(Role)
ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
USERS = {role: uuid.uuid4() for role in ROLES}
NURSE_EMPLOYEE = uuid.uuid4()


def _add_user(container: PostgresContainer, org: uuid.UUID) -> uuid.UUID:
    user_id = uuid.uuid4()
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
            " invite_expires_at) VALUES (%s, %s, %s, 'Synthetic', 'hr', 'invited', now(), now())",
            (user_id, org, f"{user_id.hex[:12]}@example.com"),
        )
    return user_id


def user_record(container: PostgresContainer, role: Role, relation: Relation) -> uuid.UUID:
    """ "Own" is the caller's account; "other" a fresh user in the org; else another org."""
    if relation == "own":
        return USERS[role]
    return _add_user(container, ORG if relation == "other" else OTHER_ORG)


def employee_record(container: PostgresContainer, role: Role, relation: Relation) -> uuid.UUID:
    """ "Own" is the matrix nurse's employee; "other" a fresh employee in the org; else
    another org's."""
    if relation == "own":
        return NURSE_EMPLOYEE
    employee_id = uuid.uuid4()
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        insert_employee(conn, employee_id, ORG if relation == "other" else OTHER_ORG)
    return employee_id


def job_role_record(container: PostgresContainer, role: Role, relation: Relation) -> str:
    """A job role with required credentials in the org; "other_org": one that only another
    org requires anything for (so it is invisible here)."""
    org, job_role = (
        (OTHER_ORG, "Matrix Other Role") if relation == "other_org" else (ORG, "Matrix Role")
    )
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO required_credentials (org_id, job_role, credential_type)"
            " VALUES (%s, %s, 'matrix_license') ON CONFLICT DO NOTHING",
            (org, job_role),
        )
    return job_role


def document_record(container: PostgresContainer, role: Role, relation: Relation) -> uuid.UUID:
    """ "Own" is a document of the matrix nurse's employee; "other" one of another employee
    in the org; else one in another org."""
    org = OTHER_ORG if relation == "other_org" else ORG
    employee = NURSE_EMPLOYEE if relation == "own" else employee_record(container, role, relation)
    document_id = uuid.uuid4()
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO documents (id, org_id, employee_id, uploaded_by, doc_type, storage_key,"
            " sha256, mime_type, size_bytes) VALUES (%s, %s, %s, %s, 'rn_license', %s, 'h',"
            " 'application/pdf', 15)",
            (document_id, org, employee, USERS["hr"], f"{org}/{uuid.uuid4().hex}"),
        )
    return document_id


def approval_record(container: PostgresContainer, role: Role, relation: Relation) -> uuid.UUID:
    """A pending review item for the caller's role (HR: low confidence; otherwise a
    Compliance Officer's failed verification), in the org or, for "other_org", outside it.
    There is no "own" approval: any item for the caller's role is theirs to decide."""
    kind, required, actions = (
        ("low_confidence", "hr", ["approve"]) if role == "hr"
        else ("failed_verification", "compliance_officer", ["confirm_fail"])
    )  # fmt: skip
    approval_id = uuid.uuid4()
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO approvals (id, org_id, thread_id, kind, step, required_role,"
            " allowed_actions) VALUES (%s, %s, %s, %s, 'review', %s, %s)",
            (approval_id, OTHER_ORG if relation == "other_org" else ORG,
             f"matrix:{approval_id}", kind, required, actions),
        )  # fmt: skip
    return approval_id


# Path parameter -> (container, caller role, relation) -> the record's ID.
RECORDS: dict[str, Callable[[PostgresContainer, Role, Relation], uuid.UUID | str]] = {
    "user_id": user_record,
    "employee_id": employee_record,
    "job_role": job_role_record,
    "document_id": document_record,
    "approval_id": approval_record,
}


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    action: Action | None  # None only for PUBLIC

    @property
    def params(self) -> list[str]:
        return re.findall(r"{(\w+)}", self.path)


def _actions(dependant: Dependant) -> list[Action]:
    found = [d.call.action for d in dependant.dependencies if isinstance(d.call, RequireAction)]
    for sub in dependant.dependencies:
        found += _actions(sub)
    return found


def app_routes() -> list[Route]:
    routes = []
    # Effective routes, flattened through included routers (with their dependencies).
    for route in iter_route_contexts(create_app(make_settings()).routes):
        if not isinstance(route.original_route, APIRoute):
            continue  # FastAPI's own docs pages
        actions = _actions(route.dependant)
        assert route.path is not None
        for method in sorted(route.methods or ()):
            assert len(actions) <= 1, f"{method} {route.path} declares several actions"
            routes.append(Route(method, route.path, actions[0] if actions else None))
    return routes


ROUTES = app_routes()
PROTECTED = [r for r in ROUTES if (r.method, r.path) not in PUBLIC]


def expected_status(action: Action, role: Role, relation: Relation | None) -> int:
    """200 stands for "allowed" (see `passed_permissions`). `relation` is None for routes
    that name no record."""
    scope = POLICY[action].get(role)
    if scope is None:
        return 403
    if relation is None:
        return 200
    if relation == "other_org":
        return 404
    if relation == "own":
        return 422 if scope is Scope.ORG_NOT_SELF else 200
    return 404 if scope in (Scope.OWN_EMPLOYEE, Scope.OWN_USER) else 200


def cases() -> list[Any]:
    out = []
    for route in PROTECTED:
        relations: tuple[Relation | None, ...] = (
            ("own", "other", "other_org") if route.params else (None,)
        )
        for role in ROLES:
            for relation in relations:
                case_id = f"{route.method} {route.path} | {role} | {relation or 'no record'}"
                out.append(pytest.param(route, role, relation, id=case_id))
    return out


# --- Static checks on the route table --------------------------------------------------


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r.method} {r.path}")
def test_route_declares_an_action_or_is_public(route: Route) -> None:
    assert (route.action is None) == ((route.method, route.path) in PUBLIC), (
        f"{route.method} {route.path}: add RequireAction(...) or list it in PUBLIC"
    )


@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r.method} {r.path}")
def test_route_is_documented_in_api_spec(route: Route) -> None:
    spec = (REPO_ROOT / "docs" / "API_SPEC.md").read_text(encoding="utf-8")
    documented = {
        (method, re.sub(r"{\w+}", "{}", path))
        for method, path in re.findall(r"`(GET|POST|PUT|PATCH|DELETE) (/v1/[^`\s]*)`", spec)
    }
    assert (route.method, re.sub(r"{\w+}", "{}", route.path)) in documented


@pytest.mark.parametrize("route", PROTECTED, ids=lambda r: f"{r.method} {r.path}")
def test_route_has_what_the_matrix_needs(route: Route) -> None:
    assert route.method == "GET" or (route.method, route.path) in REQUEST_BODIES | MULTIPART
    for param in route.params:
        assert param in RECORDS, f"add a RECORDS fixture for {{{param}}}"


def test_expected_status_follows_the_scope() -> None:
    assert expected_status(Action.USER_READ, "hr", None) == 403
    assert expected_status(Action.EMPLOYEE_READ, "hr", "other") == 200
    assert expected_status(Action.EMPLOYEE_READ, "nurse", "own") == 200
    assert expected_status(Action.EMPLOYEE_READ, "nurse", "other") == 404
    assert expected_status(Action.EMPLOYEE_READ, "hr", "other_org") == 404
    assert expected_status(Action.USER_DEACTIVATE, "admin", "own") == 422
    assert expected_status(Action.USER_DEACTIVATE, "admin", "other") == 200


@pytest.mark.parametrize(
    ("status", "code", "allowed"),
    [(200, None, True), (409, "wrong_status", True), (403, "not_allowed", False),
     (404, "not_found", False), (422, "self_change_not_allowed", False),
     (500, "internal_error", False), (503, "dependency_unavailable", False)],
)  # fmt: skip
def test_passed_permissions_counts_business_refusals_but_not_crashes(
    status: int, code: str | None, allowed: bool
) -> None:
    response = httpx.Response(status, json={"code": code} if code else {})

    assert passed_permissions(response) is allowed


# --- The matrix, against the real app ---------------------------------------------------


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Matrix Org', 'UTC'),"
            " (%s, 'Matrix Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
        insert_employee(conn, NURSE_EMPLOYEE, ORG)
        for role, user_id in USERS.items():
            conn.execute(
                "INSERT INTO users (id, org_id, email, display_name, role, status, idp_issuer,"
                " idp_subject, employee_id, invited_at, invite_expires_at, activated_at) VALUES"
                " (%s, %s, %s, 'Synthetic User', %s, 'active', %s, %s, %s, now(), now(), now())",
                (
                    user_id, ORG, f"matrix-{role}@example.com", role,
                    make_settings().oidc_issuer_url, f"matrix-{role}",
                    NURSE_EMPLOYEE if role == "nurse" else None,
                ),
            )  # fmt: skip
    return migrated


@pytest.fixture(scope="module")
def idp() -> FakeIdp:
    settings = make_settings()
    return FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)


class AnyFileStorage:
    """The matrix tests permissions, not storage: every key holds a small synthetic PDF."""

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        return None

    async def get(self, key: str) -> bytes:
        return b"%PDF-1.7 matrix"


@pytest.fixture(scope="module")
def client(seeded: PostgresContainer, idp: FakeIdp) -> Iterator[TestClient]:
    settings: Settings = make_settings().model_copy(
        update={"database_url": SecretStr(url_for(seeded, APP_LOGIN))}
    )
    app = create_app(settings)
    app.state.token_verifier = TokenVerifier(settings, httpx.AsyncClient(transport=idp.transport()))
    app.state.storage = AnyFileStorage()
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


def call(client: TestClient, route: Route, path: str, token: str | None) -> Any:
    headers = {"Idempotency-Key": str(uuid.uuid4())}  # ignored by routes that don't use it
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if (route.method, route.path) in MULTIPART:
        fields, file = MULTIPART[(route.method, route.path)]
        return client.request(route.method, path, headers=headers, data=fields, files=file)
    body = REQUEST_BODIES.get((route.method, route.path))
    params = QUERY.get((route.method, route.path))
    return client.request(route.method, path, headers=headers, json=body, params=params)


@pytest.mark.parametrize("route", PROTECTED, ids=lambda r: f"{r.method} {r.path}")
def test_route_refuses_a_request_without_a_token(client: TestClient, route: Route) -> None:
    path = route.path.format(**{p: uuid.uuid4() for p in route.params})

    assert call(client, route, path, None).status_code == 401


@pytest.mark.parametrize(("route", "role", "relation"), cases())
def test_permission_matrix(
    client: TestClient,
    idp: FakeIdp,
    seeded: PostgresContainer,
    route: Route,
    role: Role,
    relation: Relation | None,
) -> None:
    assert route.action is not None
    ids = {p: RECORDS[p](seeded, role, relation) for p in route.params if relation}
    response = call(client, route, route.path.format(**ids), idp.token(f"matrix-{role}"))

    # A name, not a record: writing it always lands in the caller's own org (RLS), so
    # "another org's name" is just a name. test_employees.py checks the other org is untouched.
    if relation == "other_org" and (route.method, route.path) in NAMED_IN_OWN_ORG:
        relation = "other"
    expected = expected_status(route.action, role, relation)
    if expected == 200:
        assert passed_permissions(response), response.text
    else:
        assert response.status_code == expected, response.text
        if expected == 422:
            assert response.json()["code"] == "self_change_not_allowed"


def passed_permissions(response: Any) -> bool:
    """Allowed means the permission checks passed. A business refusal after them (409
    wrong status, 409 version conflict) still counts; a refusal of access does not, and
    neither does a crash (5xx): an allowed route must work."""
    if response.status_code in (401, 403, 404) or response.status_code >= 500:
        return False
    return response.status_code < 400 or bool(response.json()["code"] != "self_change_not_allowed")
