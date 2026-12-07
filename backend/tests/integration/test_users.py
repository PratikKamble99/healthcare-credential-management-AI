"""User administration and sign-in, end to end on real Postgres (AUTH.md §1.3-1.4).

This is the TESTING.md "User administration and sign-in" suite. Bullet → test:
- invite → invited; first sign-in → active, issuer and subject stored:
  test_invite_creates_an_invited_user_and_audits_it,
  test_invited_user_becomes_active_on_first_sign_in_and_stays_bound
- unverified email / expired invite / never invited → refused and audited:
  test_refused_first_sign_ins_are_audited
- same email, different subject → refused: test_invited_user_becomes_active_...
- role change applies next request: test_role_change_applies_on_the_next_request
- deactivation refuses next request, reactivation restores:
  test_deactivate_blocks_the_next_request_and_reactivate_restores
- self-change → 422: test_admin_cannot_change_own_role_or_deactivate_self_but_can_rename
- last active Admin → 422 last_admin: test_two_admins_removing_each_other_at_once_...
- nurse without employee → 422, linked employee → 409: test_invalid_invites_are_refused,
  test_duplicate_email_and_linked_employee_are_conflicts,
  test_linking_a_linked_employee_conflicts_and_a_nurse_needs_one
- employee missing or in another org → 422: test_linking_an_employee_outside_the_org_is_refused
- granting Admin notifies each other Admin once: test_granting_admin_writes_...,
  test_admin_granted_job_tells_every_other_active_admin
- every action audited with old and new values:
  test_every_administration_action_is_audited_with_old_and_new_values
- bootstrap-admin: tests/integration/test_bootstrap.py
- non-Admins cannot call any user administration endpoint: tests/permissions/test_matrix.py
"""

import asyncio
import sys
import uuid
from collections.abc import Awaitable, Callable, Iterator
from typing import Any

import httpx
import procrastinate
import psycopg
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core import outbox
from app.core.config import Settings
from app.core.db import Database
from app.core.errors import ErrorCode
from app.core.idempotency import IdempotentRequest
from app.core.jobs import ProcrastinateQueue, job_app
from app.identity.domain import Principal
from app.identity.tokens import TokenVerifier
from app.main import create_app
from app.notifications import jobs as _notification_jobs  # noqa: F401  # registers jobs
from app.users import service
from app.users.schemas import DeactivateRequest, UpdateRequest
from tests.conftest import LogReader
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, insert_employee, url_for

ORG, OTHER_ORG = uuid.uuid4(), uuid.uuid4()
ADMIN, ADMIN_2, HR, OUTSIDER = (uuid.uuid4() for _ in range(4))
ISSUER = "http://localhost:8080/realms/test"  # matches the `settings` fixture
BASE = "/v1/admin/users"


def superuser(container: PostgresContainer, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def add_user(
    container: PostgresContainer, user_id: uuid.UUID, role: str, *, org: uuid.UUID = ORG,
    status: str = "active", employee_id: uuid.UUID | None = None,
) -> None:  # fmt: skip
    signed_in = status in ("active", "deactivated")
    superuser(
        container,
        "INSERT INTO users (id, org_id, email, display_name, role, status, idp_issuer,"
        " idp_subject, employee_id, invited_at, invite_expires_at) VALUES"
        " (%s, %s, %s, 'Synthetic User', %s, %s, %s, %s, %s, now(), now() + interval '1 day')",
        user_id, org, f"{user_id.hex[:8]}@example.com", role, status,
        ISSUER if signed_in else None, f"sub-{user_id}" if signed_in else None, employee_id,
    )  # fmt: skip


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    superuser(
        migrated,
        "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Users Org', 'UTC'),"
        " (%s, 'Users Other', 'UTC')",
        ORG, OTHER_ORG,
    )  # fmt: skip
    for user_id, role in ((ADMIN, "admin"), (ADMIN_2, "admin"), (HR, "hr")):
        add_user(migrated, user_id, role)
    add_user(migrated, OUTSIDER, "hr", org=OTHER_ORG)
    return migrated


@pytest.fixture
def employee(seeded: PostgresContainer) -> Callable[..., str]:
    """Makes a synthetic employee (in ORG unless told otherwise); returns its ID."""

    def make(org: uuid.UUID = ORG) -> str:
        employee_id = uuid.uuid4()
        with psycopg.connect(seeded.get_connection_url(), autocommit=True) as conn:
            insert_employee(conn, employee_id, org)
        return str(employee_id)

    return make


@pytest.fixture
def idp(settings: Settings) -> FakeIdp:
    return FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)


@pytest.fixture
def app_settings(settings: Settings, seeded: PostgresContainer) -> Settings:
    return settings.model_copy(update={"database_url": SecretStr(url_for(seeded, APP_LOGIN))})


@pytest.fixture
def client(app_settings: Settings, idp: FakeIdp) -> Iterator[TestClient]:
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


class Api:
    def __init__(self, client: TestClient, idp: FakeIdp, user_id: uuid.UUID = ADMIN) -> None:
        self.client, self.idp, self.user_id = client, idp, user_id

    def __call__(
        self, method: str, path: str = "", *, key: str | None = None, **kwargs: Any
    ) -> Any:  # Any: TestClient returns httpx2 responses
        headers = {"Authorization": f"Bearer {self.idp.token(f'sub-{self.user_id}')}"}
        if key:
            headers["Idempotency-Key"] = key
        return self.client.request(method, BASE + path, headers=headers, **kwargs)


@pytest.fixture
def api(client: TestClient, idp: FakeIdp) -> Api:
    return Api(client, idp)


def new_key() -> str:
    return str(uuid.uuid4())


def invite_body(role: str = "hr", **extra: Any) -> dict[str, Any]:
    return {"email": f"{uuid.uuid4().hex[:10]}@example.com", "display_name": "New Person",
            "role": role, **extra}  # fmt: skip


def invited(api: Api, role: str = "hr", **extra: Any) -> uuid.UUID:
    response = api("POST", key=new_key(), json=invite_body(role, **extra))
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


# --- Invite and idempotency ------------------------------------------------------------


def test_invite_creates_an_invited_user_and_audits_it(api: Api, seeded: PostgresContainer) -> None:
    response = api("POST", key=new_key(), json=invite_body("compliance_officer"))

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "invited"
    [(status, role)] = superuser(seeded, "SELECT status, role FROM users WHERE id = %s", body["id"])
    assert (status, role) == ("invited", "compliance_officer")
    [(detail,)] = superuser(
        seeded, "SELECT detail FROM audit_log WHERE action = 'user.invite' AND resource_id = %s",
        body["id"],
    )  # fmt: skip
    assert detail == {"new_role": "compliance_officer", "new_status": "invited",
                      "new_employee_id": None}  # fmt: skip


def test_same_idempotency_key_replays_and_a_different_body_conflicts(api: Api) -> None:
    key, body = new_key(), invite_body()

    first = api("POST", key=key, json=body)
    again = api("POST", key=key, json=body)
    changed = api("POST", key=key, json={**body, "display_name": "Someone Else"})

    assert (first.status_code, again.status_code) == (201, 201)
    assert again.json() == first.json()
    assert changed.status_code == 409
    assert changed.json()["code"] == "idempotency_mismatch"


def test_invite_requires_an_idempotency_key(api: Api) -> None:
    response = api("POST", json=invite_body())

    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "Idempotency-Key"


@pytest.mark.parametrize(
    "body",
    [invite_body("nurse"), invite_body("hr", employee_id=str(uuid.uuid4())),
     invite_body("hr", email="not-an-email")],
    ids=["nurse-without-employee", "employee-for-non-nurse", "bad-email"],
)  # fmt: skip
def test_invalid_invites_are_refused(api: Api, body: dict[str, Any]) -> None:
    assert api("POST", key=new_key(), json=body).status_code == 422


@pytest.mark.parametrize("where", ["missing", "other_org"])
def test_linking_an_employee_outside_the_org_is_refused(
    api: Api, employee: Callable[..., str], where: str
) -> None:
    target = str(uuid.uuid4()) if where == "missing" else employee(OTHER_ORG)
    hr = invited(api)

    invite = api("POST", key=new_key(), json=invite_body("nurse", employee_id=target))
    link = api("PATCH", f"/{hr}", json={"role": "nurse", "employee_id": target, "version": 1})

    for response in (invite, link):
        assert response.status_code == 422
        assert response.json()["detail"] == "The employee does not exist."


def test_duplicate_email_and_linked_employee_are_conflicts(
    api: Api, employee: Callable[..., str]
) -> None:
    body = invite_body()
    linked_employee = employee()
    invited(api, "nurse", employee_id=linked_employee)

    api("POST", key=new_key(), json=body)
    duplicate = api("POST", key=new_key(), json={**body, "email": body["email"].upper()})
    linked = api("POST", key=new_key(), json=invite_body("nurse", employee_id=linked_employee))

    assert duplicate.json()["code"] == "duplicate"
    assert linked.json()["code"] == "employee_already_linked"


def test_non_admin_cannot_invite(client: TestClient, idp: FakeIdp) -> None:
    response = Api(client, idp, HR)("POST", key=new_key(), json=invite_body())

    assert response.status_code == 403


# --- List and detail -------------------------------------------------------------------


def test_list_filters_and_pages_within_the_org(api: Api) -> None:
    for _ in range(3):
        invited(api, "compliance_officer")

    first = api("GET", params={"role": "compliance_officer", "limit": 2}).json()
    second = api(
        "GET", params={"role": "compliance_officer", "limit": 2, "cursor": first["next_cursor"]}
    ).json()

    ids = [u["id"] for u in first["items"] + second["items"]]
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    assert len(ids) == len(set(ids)) >= 3
    assert all(u["role"] == "compliance_officer" for u in first["items"] + second["items"])
    assert str(OUTSIDER) not in {u["id"] for u in api("GET", params={"limit": 100}).json()["items"]}


def test_other_orgs_user_is_not_found(api: Api) -> None:
    assert api("GET", f"/{OUTSIDER}").status_code == 404


def test_detail_shows_history_with_old_and_new_values(api: Api) -> None:
    user = invited(api)
    api("PATCH", f"/{user}", json={"role": "compliance_officer", "version": 1})

    history = api("GET", f"/{user}").json()["history"]

    assert [(h["action"], h["old_value"], h["new_value"]) for h in history] == [
        ("user.invite", None, "hr"),
        ("user.change_role", "hr", "compliance_officer"),
    ]
    assert history[0]["actor_id"] == str(ADMIN)


# --- Changes ---------------------------------------------------------------------------


def test_role_change_applies_on_the_next_request(
    api: Api, client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    user = uuid.uuid4()
    add_user(seeded, user, "hr")

    changed = api("PATCH", f"/{user}", json={"role": "compliance_officer", "version": 1})
    me = client.get("/v1/me", headers={"Authorization": f"Bearer {idp.token(f'sub-{user}')}"})

    assert changed.json()["role"] == "compliance_officer"
    assert changed.json()["version"] == 2
    assert me.json()["role"] == "compliance_officer"


def test_stale_version_is_a_conflict(api: Api) -> None:
    user = invited(api)
    api("PATCH", f"/{user}", json={"display_name": "Renamed", "version": 1})

    stale = api("PATCH", f"/{user}", json={"display_name": "Again", "version": 1})

    assert stale.json()["code"] == "version_conflict"


def test_admin_cannot_change_own_role_or_deactivate_self_but_can_rename(api: Api) -> None:
    version = api("GET", f"/{ADMIN}").json()["user"]["version"]

    role = api("PATCH", f"/{ADMIN}", json={"role": "hr", "version": version})
    deactivate = api("POST", f"/{ADMIN}/deactivate", key=new_key(), json={"reason": "test"})
    rename = api("PATCH", f"/{ADMIN}", json={"display_name": "Admin Renamed", "version": version})

    assert role.json()["code"] == "self_change_not_allowed"
    assert deactivate.json()["code"] == "self_change_not_allowed"
    assert rename.status_code == 200


def test_changing_a_nurse_to_another_role_unlinks_the_employee(
    api: Api, employee: Callable[..., str]
) -> None:
    nurse = invited(api, "nurse", employee_id=employee())

    changed = api("PATCH", f"/{nurse}", json={"role": "hr", "version": 1}).json()

    assert (changed["role"], changed["employee_id"]) == ("hr", None)


def test_granting_admin_writes_a_notification_to_the_outbox(
    api: Api, seeded: PostgresContainer
) -> None:
    user = invited(api)
    api("PATCH", f"/{user}", json={"role": "admin", "version": 1})

    payloads = [p for (p,) in superuser(
        seeded, "SELECT payload FROM outbox WHERE org_id = %s AND kind = %s",
        ORG, service.ADMIN_GRANTED,
    )]  # fmt: skip
    assert {"user_id": str(user), "granted_by_id": str(ADMIN)} in payloads


def test_deactivate_blocks_the_next_request_and_reactivate_restores(
    api: Api, client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    user = uuid.uuid4()
    add_user(seeded, user, "hr")
    token = {"Authorization": f"Bearer {idp.token(f'sub-{user}')}"}

    off = api("POST", f"/{user}/deactivate", key=new_key(), json={"reason": "left"})
    blocked = client.get("/v1/me", headers=token)
    again = api("POST", f"/{user}/deactivate", key=new_key(), json={"reason": "left"})
    on = api("POST", f"/{user}/reactivate", key=new_key())

    assert off.json() == {"status": "deactivated"}
    assert blocked.json()["code"] == "user_deactivated"
    assert again.json()["code"] == "wrong_status"
    assert on.json() == {"status": "active"}
    assert client.get("/v1/me", headers=token).status_code == 200


def test_reactivating_someone_who_never_signed_in_reinvites_them(api: Api) -> None:
    user = invited(api)
    api("POST", f"/{user}/deactivate", key=new_key(), json={"reason": "mistake"})

    assert api("POST", f"/{user}/reactivate", key=new_key()).json() == {"status": "invited"}
    assert api("POST", f"/{user}/reactivate", key=new_key()).json()["code"] == "wrong_status"


def test_resend_invite_renews_expired_invites_only(api: Api, seeded: PostgresContainer) -> None:
    expired = uuid.uuid4()
    add_user(seeded, expired, "hr", status="expired")

    renewed = api("POST", f"/{expired}/resend-invite")
    active = api("POST", f"/{HR}/resend-invite")

    assert renewed.status_code == 200
    assert api("GET", f"/{expired}").json()["user"]["status"] == "invited"
    assert active.json()["code"] == "wrong_status"


def test_linking_a_linked_employee_conflicts_and_a_nurse_needs_one(
    api: Api, employee: Callable[..., str]
) -> None:
    linked_employee = employee()
    invited(api, "nurse", employee_id=linked_employee)
    other_nurse = invited(api, "nurse", employee_id=employee())
    hr = invited(api)

    taken = api("PATCH", f"/{other_nurse}", json={"employee_id": linked_employee, "version": 1})
    unlinked = api("PATCH", f"/{hr}", json={"role": "nurse", "version": 1})

    assert taken.json()["code"] == "employee_already_linked"
    assert unlinked.status_code == 422


# --- Sign-in after an invite (TESTING.md "User administration and sign-in") ---------------


def me(client: TestClient, token: str) -> Any:
    return client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})


def test_invited_user_becomes_active_on_first_sign_in_and_stays_bound(
    api: Api, client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    body = invite_body("compliance_officer")
    user = uuid.UUID(api("POST", key=new_key(), json=body).json()["id"])

    first = me(client, idp.token("sub-new-person", email=body["email"]))
    later = me(client, idp.token("sub-new-person"))  # later sign-ins match the subject only
    impostor = me(client, idp.token("sub-someone-else", email=body["email"]))

    assert (first.json()["user_id"], first.json()["role"]) == (str(user), "compliance_officer")
    assert later.status_code == 200
    assert impostor.json()["code"] == "user_not_registered"
    assert superuser(
        seeded, "SELECT status, idp_issuer, idp_subject FROM users WHERE id = %s", user
    ) == [("active", ISSUER, "sub-new-person")]


@pytest.mark.parametrize(
    ("state", "claims", "code", "reason"),
    [
        ("invited", {"email_verified": False}, "email_not_verified", "email_not_verified"),
        ("expired", {}, "invite_expired", "invite_expired"),
        ("never_invited", {}, "user_not_registered", "not_registered"),
    ],
)
def test_refused_first_sign_ins_are_audited(
    api: Api, client: TestClient, idp: FakeIdp, seeded: PostgresContainer,
    state: str, claims: dict[str, Any], code: str, reason: str,
) -> None:  # fmt: skip
    email = f"{uuid.uuid4().hex[:10]}@example.com"
    if state != "never_invited":
        user = invited(api, email=email)
        if state == "expired":
            superuser(seeded, "UPDATE users SET invite_expires_at = now() - interval '1 day'"
                      " WHERE id = %s", user)  # fmt: skip

    response = me(client, idp.token(f"sub-{uuid.uuid4()}", email=email, **claims))

    assert response.json()["code"] == code
    audited = superuser(
        seeded,
        "SELECT detail->>'reason' FROM audit_log WHERE action = 'auth.sign_in_refused'"
        " AND request_id = %s",
        response.headers["X-Request-ID"],
    )
    assert audited == [(reason,)]


def test_every_administration_action_is_audited_with_old_and_new_values(
    api: Api, seeded: PostgresContainer, employee: Callable[..., str]
) -> None:
    first_employee, new_employee = employee(), employee()
    user = invited(api, "nurse", employee_id=first_employee)
    api("PATCH", f"/{user}", json={"employee_id": new_employee, "version": 1})
    api("PATCH", f"/{user}", json={"display_name": "Renamed Person", "version": 2})
    api("PATCH", f"/{user}", json={"role": "hr", "version": 3})
    api("POST", f"/{user}/deactivate", key=new_key(), json={"reason": "a private reason"})
    api("POST", f"/{user}/reactivate", key=new_key())
    superuser(seeded, "UPDATE users SET status = 'expired' WHERE id = %s", user)
    api("POST", f"/{user}/resend-invite")

    trail = superuser(
        seeded,
        "SELECT action, user_id, detail FROM audit_log WHERE resource_id = %s ORDER BY id",
        str(user),
    )

    assert all(actor == ADMIN for _, actor, _ in trail)
    assert [(action, detail) for action, _, detail in trail] == [
        ("user.invite", {"new_role": "nurse", "new_status": "invited",
                         "new_employee_id": first_employee}),
        ("user.link_employee", {"old_employee_id": first_employee,
                                "new_employee_id": new_employee}),
        ("user.update", {}),
        ("user.change_role", {"old_role": "nurse", "new_role": "hr"}),
        ("user.link_employee", {"old_employee_id": new_employee, "new_employee_id": None}),
        ("user.deactivate", {"old_status": "invited", "new_status": "deactivated"}),
        ("user.reactivate", {"old_status": "deactivated", "new_status": "invited"}),
        ("user.resend_invite", {"old_status": "expired", "new_status": "invited"}),
    ]  # fmt: skip
    assert "private reason" not in str(trail)
    assert "Renamed" not in str(trail)


# --- Last Admin and the notification job ------------------------------------------------


async def _demote(db: Database, actor: Principal, target: uuid.UUID) -> object:
    return await service.update_user(db, actor, target, UpdateRequest(role="hr", version=1))


async def _deactivate(db: Database, actor: Principal, target: uuid.UUID) -> object:
    idem = IdempotentRequest(new_key(), f"POST {BASE}/{target}/deactivate", None)
    return await service.deactivate(db, actor, target, DeactivateRequest(reason="race"), idem)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [_demote, _deactivate], ids=["demote", "deactivate"])
async def test_two_admins_removing_each_other_at_once_leave_one_admin(
    app_settings: Settings,
    seeded: PostgresContainer,
    change: Callable[[Database, Principal, uuid.UUID], Awaitable[object]],
) -> None:
    # Sequentially this cannot happen (the caller is always another active Admin), so the
    # last-Admin rule matters exactly when two Admins act at the same moment.
    org = uuid.uuid4()
    first, second = uuid.uuid4(), uuid.uuid4()
    superuser(seeded, "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Race', 'UTC')",
              org)  # fmt: skip
    for admin in (first, second):
        add_user(seeded, admin, "admin", org=org)
    db = Database(app_settings)

    def as_admin(user: uuid.UUID) -> Principal:
        return Principal(user_id=user, org_id=org, role="admin", employee_id=None, request_id="r")

    try:
        results = await asyncio.gather(
            change(db, as_admin(first), second),
            change(db, as_admin(second), first),
            return_exceptions=True,
        )
    finally:
        await db.dispose()

    errors = [r for r in results if isinstance(r, BaseException)]
    assert [getattr(e, "code", e) for e in errors] == [ErrorCode.LAST_ADMIN]
    active_admins = superuser(
        seeded,
        "SELECT count(*) FROM users WHERE org_id = %s AND role = 'admin' AND status = 'active'",
        org,
    )
    assert active_admins == [(1,)]


@pytest.mark.asyncio
async def test_admin_granted_job_tells_every_other_active_admin(
    app_settings: Settings, seeded: PostgresContainer, capture_logs: Callable[[], LogReader]
) -> None:
    org, new_admin, other_admin, third_admin = (uuid.uuid4() for _ in range(4))
    superuser(seeded, "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Job', 'UTC')",
              org)  # fmt: skip
    for admin in (new_admin, other_admin, third_admin):
        add_user(seeded, admin, "admin", org=org)
    add_user(seeded, uuid.uuid4(), "admin", org=org, status="deactivated")  # not told
    add_user(seeded, uuid.uuid4(), "hr", org=org)  # not an Admin: not told
    db = Database(app_settings)
    create_app(app_settings)  # configures logging for capture_logs
    logs = capture_logs()
    try:
        async with db.unit_of_work(
            Principal(user_id=other_admin, org_id=org, role="admin", employee_id=None,
                      request_id="r").rls()
        ) as session:  # fmt: skip
            await outbox.add(session, org, service.ADMIN_GRANTED,
                             {"user_id": new_admin, "granted_by_id": other_admin})  # fmt: skip
        await outbox.dispatch_pending(db, ProcrastinateQueue(), max_attempts=5)
        conninfo = url_for(seeded, APP_LOGIN).replace("postgresql+psycopg", "postgresql")
        with job_app.replace_connector(procrastinate.PsycopgConnector(conninfo=conninfo)):
            async with job_app.open_async():
                await job_app.run_worker_async(
                    wait=False, install_signal_handlers=False, listen_notify=False,
                    queues=["default"], additional_context={"db": db},
                )  # fmt: skip
    finally:
        await db.dispose()

    notices = [line for line in logs() if line["event"] == "notification.admin_granted"
               and line.get("user_id") == str(new_admin)]  # fmt: skip
    recipients = [str(n["recipient_id"]) for n in notices]
    assert sorted(recipients) == sorted([str(other_admin), str(third_admin)])  # once each
