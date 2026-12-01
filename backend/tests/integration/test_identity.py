"""Sign-in outcomes (AUTH.md §1.3) and GET /v1/me, end to end on real Postgres."""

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
from app.core.db import Database, UnsafeDatabaseLoginError
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.fakes.idp import FakeIdp
from tests.integration.pg import MIGRATOR_LOGIN, url_for


def uid(n: int) -> uuid.UUID:
    return uuid.UUID(f"00000000-0000-7000-8000-{0x100000 + n:012x}")


ORG, OTHER_ORG = uid(0xA), uid(0xB)
ACTIVE_HR, INVITED_CO, EXPIRED, DEACTIVATED, TWIN_A, TWIN_B, ADMIN = (uid(n) for n in range(1, 8))
MFA_ADMIN, LOGIN_HR = uid(8), uid(9)
ISSUER = "http://localhost:8080/realms/test"  # matches the conftest `settings` fixture


def add_user(conn: psycopg.Connection[Any], user_id: uuid.UUID, **fields: Any) -> None:
    row = {
        "id": user_id, "org_id": ORG, "email": f"{user_id.hex[-6:]}@example.com",
        "display_name": "Synthetic User", "role": "hr", "status": "invited",
        "invite_expires_at": "2999-01-01T00:00:00Z",
    } | fields  # fmt: skip
    marks = ", ".join(["%s"] * len(row))
    conn.execute(
        f"INSERT INTO users ({', '.join(row)}, invited_at) VALUES ({marks}, now())",  # noqa: S608  # columns are literals above; values are bound
        list(row.values()),
    )


@pytest.fixture(scope="module")
def seeded(migrated: PostgresContainer) -> PostgresContainer:
    issuer = ISSUER
    with psycopg.connect(migrated.get_connection_url(), autocommit=True) as conn:
        conn.execute(
            "INSERT INTO organizations (id, name, timezone) VALUES (%s, 'Id Org', 'UTC'),"
            " (%s, 'Id Other', 'UTC')",
            (ORG, OTHER_ORG),
        )
        add_user(conn, ACTIVE_HR, status="active", idp_issuer=issuer, idp_subject="sub-hr")
        add_user(
            conn, ADMIN, role="admin", status="active", idp_issuer=issuer, idp_subject="sub-ad"
        )
        add_user(
            conn, MFA_ADMIN, role="admin", status="active", idp_issuer=issuer,
            idp_subject="sub-mfa-admin",
        )  # fmt: skip
        add_user(conn, LOGIN_HR, status="active", idp_issuer=issuer, idp_subject="sub-login")
        add_user(conn, INVITED_CO, role="compliance_officer", email="Invited.CO@example.com")
        add_user(conn, EXPIRED, email="late@example.com", invite_expires_at="2000-01-01T00:00:00Z")
        add_user(conn, DEACTIVATED, status="deactivated", idp_issuer=issuer, idp_subject="sub-gone")
        add_user(conn, TWIN_A, email="twin@example.com")
        add_user(conn, TWIN_B, email="twin@example.com", org_id=OTHER_ORG)
        conn.execute(
            "INSERT INTO feature_flags (org_id, key, enabled, roles, user_ids) VALUES"
            " (%s, 'everyone', true, '{}', '{}'), (%s, 'hr-only', true, '{hr}', '{}'),"
            " (%s, 'admins-only', true, '{admin}', '{}'), (%s, 'off', false, '{}', '{}')",
            (ORG, ORG, ORG, ORG),
        )
    return migrated


@pytest.fixture
def idp(settings: Settings) -> FakeIdp:
    return FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)


@pytest.fixture
def client(seeded: PostgresContainer, settings: Settings, idp: FakeIdp) -> Iterator[TestClient]:
    app_settings = settings.model_copy(
        update={"database_url": SecretStr(url_for(seeded, ("app_rw", "test-app-pw")))}
    )
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    # psycopg's async mode cannot run on Windows' default Proactor event loop.
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}
    with TestClient(app, backend_options=options) as test_client:
        yield test_client


def superuser_rows(container: PostgresContainer, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


def get_me(client: TestClient, token: str) -> Any:  # Any: TestClient returns httpx2 responses
    return client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})


def test_active_user_gets_their_account_and_flags(client: TestClient, idp: FakeIdp) -> None:
    response = get_me(client, idp.token("sub-hr"))

    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(ACTIVE_HR),
        "org_id": str(ORG),
        "role": "hr",
        "status": "active",
        "employee_id": None,
        "display_name": "Synthetic User",
        "feature_flags": ["everyone", "hr-only"],
    }


def test_missing_token_is_401_with_bearer_challenge(client: TestClient) -> None:
    response = client.get("/v1/me")

    assert response.status_code == 401
    assert response.json()["code"] == "not_authenticated"
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_first_sign_in_activates_the_invite_by_email_ignoring_case(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    token = idp.token("sub-new-co", email="invited.co@EXAMPLE.com")

    first = get_me(client, token)
    again = get_me(client, idp.token("sub-new-co"))  # later sign-ins match on subject only

    assert first.status_code == 200
    assert first.json()["role"] == "compliance_officer"
    assert again.status_code == 200
    [(status, subject)] = superuser_rows(
        seeded, "SELECT status, idp_subject FROM users WHERE id = %s", INVITED_CO
    )
    assert (status, subject) == ("active", "sub-new-co")
    assert superuser_rows(
        seeded, "SELECT 1 FROM audit_log WHERE action = 'user.activated' AND user_id = %s",
        INVITED_CO,
    )  # fmt: skip


def test_unverified_email_cannot_claim_an_invite(client: TestClient, idp: FakeIdp) -> None:
    token = idp.token("sub-x", email="twin@example.com", email_verified=False)

    assert get_me(client, token).json()["code"] == "email_not_verified"


def test_expired_invite_is_refused_and_marked_expired(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    response = get_me(client, idp.token("sub-late", email="late@example.com"))

    assert response.status_code == 403
    assert response.json()["code"] == "invite_expired"
    assert superuser_rows(seeded, "SELECT status FROM users WHERE id = %s", EXPIRED) == [
        ("expired",)
    ]


def test_unknown_person_is_refused_and_audited_without_email(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    response = get_me(client, idp.token("sub-stranger", email="stranger@example.com"))

    assert response.status_code == 403
    assert response.json()["code"] == "user_not_registered"
    rows = superuser_rows(
        seeded,
        "SELECT actor_type, detail::text FROM audit_log WHERE org_id IS NULL"
        " AND detail->>'reason' = 'not_registered' AND request_id = %s",
        response.headers["X-Request-ID"],
    )
    [(actor_type, detail)] = rows
    assert actor_type == "anonymous"
    assert "stranger" not in detail
    assert "sub-stranger" not in detail  # only a hash of the subject


def test_same_email_invited_in_two_orgs_is_refused(client: TestClient, idp: FakeIdp) -> None:
    response = get_me(client, idp.token("sub-twin", email="twin@example.com"))

    assert response.json()["code"] == "user_not_registered"


def test_deactivated_user_is_refused(client: TestClient, idp: FakeIdp) -> None:
    assert get_me(client, idp.token("sub-gone")).json()["code"] == "user_deactivated"


def test_role_change_and_deactivation_apply_on_the_next_request(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    token = idp.token("sub-ad")
    assert get_me(client, token).json()["role"] == "admin"

    superuser_rows(seeded, "UPDATE users SET role = 'hr' WHERE id = %s RETURNING id", ADMIN)
    assert get_me(client, token).json()["role"] == "hr"

    superuser_rows(
        seeded, "UPDATE users SET status = 'deactivated' WHERE id = %s RETURNING id", ADMIN
    )
    assert get_me(client, token).json()["code"] == "user_deactivated"


@pytest.mark.parametrize(
    ("claims", "drop", "status"),
    [
        ({"amr": ["pwd", "otp"]}, (), 200),
        ({"amr": ["mfa"]}, (), 200),
        ({"amr": ["pwd"]}, (), 403),  # password only
        ({"amr": "otp"}, (), 403),  # malformed claim proves nothing
        ({}, ("amr",), 403),  # no claim: refused under the default `required`
    ],
    ids=["otp", "mfa", "password-only", "malformed", "no-claim"],
)
def test_admin_requests_need_multi_factor_sign_in(
    client: TestClient, idp: FakeIdp, claims: dict[str, Any], drop: tuple[str, ...],
    status: int,
) -> None:  # fmt: skip
    response = get_me(client, idp.token("sub-mfa-admin", drop=drop, **claims))

    assert response.status_code == status
    if status == 403:
        assert response.json()["code"] == "mfa_required"


def test_mfa_refusal_is_audited(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    response = get_me(client, idp.token("sub-mfa-admin", amr=["pwd"]))

    assert superuser_rows(
        seeded,
        "SELECT user_id, detail->>'reason' FROM audit_log WHERE request_id = %s",
        response.headers["X-Request-ID"],
    ) == [(MFA_ADMIN, "mfa_required")]


def test_non_admins_need_no_mfa_claim(client: TestClient, idp: FakeIdp) -> None:
    assert get_me(client, idp.token("sub-hr", drop=("amr",))).status_code == 200


def test_when_claimed_trusts_tokens_without_an_amr_claim(
    seeded: PostgresContainer, settings: Settings, idp: FakeIdp
) -> None:
    app_settings = settings.model_copy(
        update={
            "database_url": SecretStr(url_for(seeded, ("app_rw", "test-app-pw"))),
            "oidc_admin_mfa": "when_claimed",
        }
    )
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}

    with TestClient(app, backend_options=options) as test_client:
        unclaimed = get_me(test_client, idp.token("sub-mfa-admin", drop=("amr",)))
        password_only = get_me(test_client, idp.token("sub-mfa-admin", amr=["pwd"]))

    assert unclaimed.status_code == 200
    assert password_only.json()["code"] == "mfa_required"  # a claim present is still checked


def last_login(container: PostgresContainer, user: uuid.UUID) -> tuple[Any, ...]:
    [row] = superuser_rows(
        container,
        "SELECT last_login_at IS NOT NULL, now() - last_login_at < interval '1 minute', version"
        " FROM users WHERE id = %s",
        user,
    )
    return row


def set_last_login(container: PostgresContainer, user: uuid.UUID, ago: str | None) -> None:
    value = None if ago is None else f"now() - interval '{ago}'"
    superuser_rows(
        container,
        f"UPDATE users SET last_login_at = {value or 'NULL'} WHERE id = %s RETURNING id",  # noqa: S608  # constants
        user,
    )


@pytest.mark.parametrize(
    ("before", "refreshed"),
    [(None, True), ("1 hour", True), ("5 minutes", False)],
    ids=["never", "an-hour-ago", "within-15-minutes"],
)
def test_later_sign_ins_record_last_login_at_most_every_15_minutes(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer,
    before: str | None, refreshed: bool,
) -> None:  # fmt: skip
    set_last_login(seeded, LOGIN_HR, before)
    version = last_login(seeded, LOGIN_HR)[2]

    assert get_me(client, idp.token("sub-login")).status_code == 200

    assert last_login(seeded, LOGIN_HR) == (True, refreshed, version)  # version untouched


def test_refused_requests_do_not_record_a_sign_in(
    client: TestClient, idp: FakeIdp, seeded: PostgresContainer
) -> None:
    set_last_login(seeded, MFA_ADMIN, None)

    assert get_me(client, idp.token("sub-mfa-admin", amr=["pwd"])).status_code == 403
    assert get_me(client, idp.token("sub-gone")).status_code == 403

    assert last_login(seeded, MFA_ADMIN)[0] is False
    assert superuser_rows(seeded, "SELECT last_login_at FROM users WHERE id = %s", DEACTIVATED) == [
        (None,)
    ]


@pytest.mark.asyncio
async def test_app_login_sees_no_users_without_an_rls_context(
    seeded: PostgresContainer, settings: Settings
) -> None:
    db = Database(
        settings.model_copy(
            update={"database_url": SecretStr(url_for(seeded, ("app_rw", "test-app-pw")))}
        )
    )
    try:
        async with db.identity_transaction() as conn:
            count = (await conn.exec_driver_sql("SELECT count(*) FROM users")).scalar_one()
    finally:
        await db.dispose()

    assert count == 0


@pytest.mark.asyncio
async def test_migration_login_is_refused_by_the_app(
    seeded: PostgresContainer, settings: Settings
) -> None:
    db = Database(
        settings.model_copy(update={"database_url": SecretStr(url_for(seeded, MIGRATOR_LOGIN))})
    )
    try:
        with pytest.raises(UnsafeDatabaseLoginError):
            async with db.identity_transaction() as conn:
                await conn.exec_driver_sql("SELECT 1")
    finally:
        await db.dispose()
