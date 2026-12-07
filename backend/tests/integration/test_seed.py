"""`make seed` (AUTH.md §1.6) on a brand-new database per test."""

import asyncio
import json
import sys

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import REPO_ROOT, Settings
from app.identity.tokens import TokenVerifier
from app.main import create_app
from app.seed import (
    ORG_ID,
    REQUIRED_CREDENTIALS,
    USERS,
    SeedRefusedError,
    load_seed_settings,
    seed,
)
from tests.fakes.idp import FakeIdp
from tests.integration.pg import APP_LOGIN, MIGRATOR_LOGIN, db_url
from tests.integration.pg import db_rows as rows


def test_seed_creates_one_invited_user_per_role_and_is_safe_to_rerun(
    postgres: PostgresContainer, fresh_db: str
) -> None:
    settings = load_seed_settings(
        _env_file=None, app_env="local",
        database_migration_url=db_url(postgres, MIGRATOR_LOGIN, fresh_db),
    )  # fmt: skip

    first, again = seed(settings), seed(settings)

    assert (first, again) == (4, 0)
    users = rows(postgres, fresh_db, "SELECT role, status, org_id FROM users ORDER BY role")
    assert users == [
        (role, "invited", ORG_ID) for role in ("admin", "compliance_officer", "hr", "nurse")
    ]
    assert rows(postgres, fresh_db, "SELECT count(*) FROM audit_log") == [(4,)]
    # The demo nurse's employee exists (the users FK requires it), once.
    assert rows(
        postgres, fresh_db,
        "SELECT u.employee_id = e.id FROM users u JOIN employees e ON e.org_id = u.org_id"
        " WHERE u.role = 'nurse'",
    ) == [(True,)]  # fmt: skip
    assert rows(postgres, fresh_db, "SELECT count(*) FROM required_credentials") == [
        (len(REQUIRED_CREDENTIALS),)
    ]


@pytest.mark.parametrize("app_env", ["staging", "production"])
def test_seed_refuses_outside_development(
    postgres: PostgresContainer, fresh_db: str, app_env: str
) -> None:
    settings = load_seed_settings(
        _env_file=None, app_env=app_env,
        database_migration_url=db_url(postgres, MIGRATOR_LOGIN, fresh_db),
    )  # fmt: skip

    with pytest.raises(SeedRefusedError, match="not_a_development_environment"):
        seed(settings)

    assert rows(postgres, fresh_db, "SELECT count(*) FROM users") == [(0,)]


def test_seeded_emails_match_the_keycloak_realm() -> None:
    realm = json.loads(
        (REPO_ROOT / "docker" / "keycloak" / "hc-credentials-realm.json").read_text("utf-8")
    )

    assert {u["email"] for u in realm["users"]} == {email for _, email, _, _ in USERS}


def test_each_seeded_user_signs_in_with_their_role(
    postgres: PostgresContainer, fresh_db: str, settings: Settings
) -> None:
    seed(
        load_seed_settings(
            _env_file=None, app_env="local",
            database_migration_url=db_url(postgres, MIGRATOR_LOGIN, fresh_db),
        )
    )  # fmt: skip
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
        roles = {
            email: client.get(
                "/v1/me",
                headers={"Authorization": f"Bearer {idp.token(f'kc-{role}', email=email)}"},
            ).json()["role"]
            for _, email, _, role in USERS
        }

    assert roles == {email: role for _, email, _, role in USERS}
