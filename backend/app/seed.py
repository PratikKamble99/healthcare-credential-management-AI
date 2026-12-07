"""`make seed`: synthetic demo data for local development (AUTH.md §1.6).

Creates a demo organization, the required credentials of its job roles, the demo nurse's
employee record, and one invited user per role, with the emails of the
Keycloak accounts in docker/keycloak/hc-credentials-realm.json. Each becomes active on
first sign-in, exactly like production; there is no login bypass.

An operator command run as app_migrator, like `make bootstrap-admin`. Refuses unless
APP_ENV is `local` or `test`. Safe to run again: existing rows are left as they are.
All data is synthetic.

Run: `uv run python -m app.seed` (from backend/).
"""

import json
import sys
import uuid
from typing import Literal

import structlog
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Connection, create_engine, pool, text

from app.core.config import REPO_ROOT, SettingsError
from app.core.logging import configure_logging

log = structlog.get_logger()

# Fixed IDs so the seed is idempotent and easy to recognise.
ORG_ID = uuid.UUID("00000000-0000-4000-8000-00000000de00")
NURSE_EMPLOYEE_ID = uuid.UUID("00000000-0000-4000-8000-00000000de01")
# (user ID, Keycloak email, display name, role). Emails match the Keycloak realm file.
USERS = [
    (uuid.UUID("00000000-0000-4000-8000-00000000de10"), "hr@example.com", "Demo HR", "hr"),
    (uuid.UUID("00000000-0000-4000-8000-00000000de11"), "nurse@example.com", "Demo Nurse",
     "nurse"),
    (uuid.UUID("00000000-0000-4000-8000-00000000de12"), "compliance@example.com",
     "Demo Compliance Officer", "compliance_officer"),
    (uuid.UUID("00000000-0000-4000-8000-00000000de13"), "admin@example.com", "Demo Admin",
     "admin"),
]  # fmt: skip
# (job role, credential type, registry check): what each demo job role must hold.
REQUIRED_CREDENTIALS = [
    ("Registered Nurse", "rn_license", True),
    ("Registered Nurse", "bls_certification", False),
    ("Licensed Practical Nurse", "lpn_license", True),
    ("Licensed Practical Nurse", "bls_certification", False),
]
INVITE_DAYS = 365  # long-lived: local sign-in should not expire between sessions


class SeedSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", env_ignore_empty=True,
        extra="ignore", frozen=True,
    )  # fmt: skip
    app_env: Literal["local", "test", "staging", "production"]
    database_migration_url: SecretStr


class SeedRefusedError(Exception):
    """`reason` is a fixed code, never PHI."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def load_seed_settings(**overrides: object) -> SeedSettings:
    try:
        return SeedSettings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        names = sorted({str(err["loc"][0]).upper() for err in exc.errors()})
        raise SettingsError(f"Invalid or missing settings: {', '.join(names)}") from None


def seed(settings: SeedSettings) -> int:
    """Insert what is missing. Returns how many users were added."""
    if settings.app_env not in ("local", "test"):
        raise SeedRefusedError("not_a_development_environment")
    engine = create_engine(
        settings.database_migration_url.get_secret_value(), poolclass=pool.NullPool
    )
    try:
        with engine.begin() as conn:
            return _insert(conn)
    finally:
        engine.dispose()


def _insert(conn: Connection) -> int:
    conn.execute(
        text(
            "INSERT INTO organizations (id, name, timezone)"
            " VALUES (:id, 'Demo Hospital (synthetic)', 'America/New_York')"
            " ON CONFLICT (id) DO NOTHING"
        ),
        {"id": ORG_ID},
    )
    conn.execute(
        text(
            "INSERT INTO employees (id, org_id, first_name, last_name, email, job_role, status)"
            " VALUES (:id, :org_id, 'Demo', 'Nurse', 'nurse@example.com', 'Registered Nurse',"
            " 'active') ON CONFLICT DO NOTHING"
        ),
        {"id": NURSE_EMPLOYEE_ID, "org_id": ORG_ID},
    )
    for job_role, credential_type, registry_check in REQUIRED_CREDENTIALS:
        conn.execute(
            text(
                "INSERT INTO required_credentials (org_id, job_role, credential_type,"
                " registry_check) VALUES (:org_id, :job_role, :credential_type, :registry_check)"
                " ON CONFLICT DO NOTHING"
            ),
            {"org_id": ORG_ID, "job_role": job_role, "credential_type": credential_type,
             "registry_check": registry_check},
        )  # fmt: skip
    added = 0
    for user_id, email, name, role in USERS:
        inserted = conn.execute(
            text(
                "INSERT INTO users (id, org_id, email, display_name, role, status, employee_id,"
                " invited_at, invite_expires_at) VALUES (:id, :org_id, :email, :name, :role,"
                " 'invited', :employee_id, now(), now() + make_interval(days => :days))"
                " ON CONFLICT DO NOTHING"
            ),
            {"id": user_id, "org_id": ORG_ID, "email": email, "name": name, "role": role,
             "employee_id": NURSE_EMPLOYEE_ID if role == "nurse" else None,
             "days": INVITE_DAYS},
        )  # fmt: skip
        if inserted.rowcount:
            added += 1
            conn.execute(
                text(
                    "INSERT INTO audit_log (org_id, actor_type, action, resource, resource_id,"
                    " detail) VALUES (:org_id, 'system', 'user.invite', 'user', :user_id,"
                    " CAST(:detail AS jsonb))"
                ),
                {"org_id": ORG_ID, "user_id": str(user_id),
                 "detail": json.dumps({"new_role": role, "new_status": "invited"})},
            )  # fmt: skip
    return added


def main() -> int:
    configure_logging("INFO")
    try:
        added = seed(load_seed_settings())
    except SettingsError as exc:
        log.error(str(exc), reason_code="settings")  # names the settings, never values
        return 1
    except SeedRefusedError as exc:
        log.error("seed.refused", reason_code=exc.reason)
        return 1
    log.info("seed.done", org_id=ORG_ID, user_count=added)
    return 0


if __name__ == "__main__":
    sys.exit(main())
