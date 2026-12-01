"""`make bootstrap-admin` (AUTH.md §1.5) on a brand-new database per test."""

import asyncio
import sys
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.bootstrap import (
    BootstrapRefusedError,
    BootstrapSettings,
    bootstrap_admin,
    load_bootstrap_settings,
)
from app.core.config import Settings, SettingsError
from app.identity.tokens import TokenVerifier
from app.main import create_app
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, MIGRATOR_LOGIN, db_url
from tests.integration.pg import db_rows as rows

EMAIL = "first.admin@example.com"


def settings_for(postgres: PostgresContainer, name: str, **extra: object) -> BootstrapSettings:
    values: dict[str, object] = {
        "database_migration_url": db_url(postgres, MIGRATOR_LOGIN, name),
        "bootstrap_admin_email": EMAIL,
        "bootstrap_org_name": "Synthetic Hospital",
        "org_timezone": "America/Chicago",
        **extra,
    }
    return load_bootstrap_settings(_env_file=None, **values)


def test_creates_the_organization_and_an_invited_admin_with_audit(
    postgres: PostgresContainer, fresh_db: str
) -> None:
    org_id, user_id = bootstrap_admin(settings_for(postgres, fresh_db))

    assert rows(postgres, fresh_db, "SELECT id, name, timezone FROM organizations") == [
        (org_id, "Synthetic Hospital", "America/Chicago")
    ]
    assert rows(postgres, fresh_db, "SELECT id, email, role, status, invited_by FROM users") == [
        (user_id, EMAIL, "admin", "invited", None)
    ]
    assert rows(
        postgres, fresh_db, "SELECT actor_type, user_id, action, resource_id, detail FROM audit_log"
    ) == [("system", None, "user.invite", str(user_id),
           {"new_role": "admin", "new_status": "invited"})]  # fmt: skip


def test_second_run_is_refused(postgres: PostgresContainer, fresh_db: str) -> None:
    settings = settings_for(postgres, fresh_db)
    bootstrap_admin(settings)

    with pytest.raises(BootstrapRefusedError, match="admin_exists"):
        bootstrap_admin(settings_for(postgres, fresh_db, bootstrap_admin_email="b@example.com"))

    assert rows(postgres, fresh_db, "SELECT count(*) FROM users") == [(1,)]


def test_refused_while_any_admin_exists_even_deactivated(
    postgres: PostgresContainer, fresh_db: str
) -> None:
    _, user_id = bootstrap_admin(settings_for(postgres, fresh_db))
    rows(postgres, fresh_db, "UPDATE users SET status = 'deactivated' WHERE id = %s", user_id)

    with pytest.raises(BootstrapRefusedError, match="admin_exists"):
        bootstrap_admin(settings_for(postgres, fresh_db, bootstrap_admin_email="c@example.com"))


def test_reuses_the_only_organization(postgres: PostgresContainer, fresh_db: str) -> None:
    existing = uuid.uuid4()
    rows(postgres, fresh_db, "INSERT INTO organizations VALUES (%s, 'Existing', 'UTC')", existing)

    org_id, _ = bootstrap_admin(settings_for(postgres, fresh_db, bootstrap_org_name=None))

    assert org_id == existing


@pytest.mark.parametrize(
    ("orgs", "org_name", "reason"),
    [(2, "Synthetic Hospital", "several_organizations"), (0, None, "org_name_missing")],
)
def test_refuses_when_the_organization_is_unclear(
    postgres: PostgresContainer, fresh_db: str, orgs: int, org_name: str | None, reason: str
) -> None:
    for _ in range(orgs):
        rows(
            postgres, fresh_db, "INSERT INTO organizations VALUES (%s, 'Org', 'UTC')", uuid.uuid4()
        )

    with pytest.raises(BootstrapRefusedError, match=reason):
        bootstrap_admin(settings_for(postgres, fresh_db, bootstrap_org_name=org_name))

    assert rows(postgres, fresh_db, "SELECT count(*) FROM users") == [(0,)]


def test_missing_email_names_the_setting_without_values() -> None:
    with pytest.raises(SettingsError, match="BOOTSTRAP_ADMIN_EMAIL") as raised:
        load_bootstrap_settings(
            _env_file=None, database_migration_url="postgresql+psycopg://m:secret-pw@h/db"
        )

    assert "secret-pw" not in str(raised.value)


def test_bootstrapped_admin_can_sign_in_and_is_admin(
    postgres: PostgresContainer, fresh_db: str, settings: Settings
) -> None:
    bootstrap_admin(settings_for(postgres, fresh_db))
    app_settings = settings.model_copy(
        update={"database_url": SecretStr(db_url(postgres, APP_LOGIN, fresh_db))}
    )
    idp = FakeIdp(settings.oidc_issuer_url, settings.oidc_audience)
    app = create_app(app_settings)
    app.state.token_verifier = TokenVerifier(
        app_settings, httpx.AsyncClient(transport=idp.transport())
    )
    options = {"loop_factory": asyncio.SelectorEventLoop} if sys.platform == "win32" else {}

    with TestClient(app, backend_options=options) as client:
        token = idp.token("sub-first-admin", email=EMAIL)
        me = client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert me.status_code == 200, me.text
    assert (me.json()["role"], me.json()["status"]) == ("admin", "active")
