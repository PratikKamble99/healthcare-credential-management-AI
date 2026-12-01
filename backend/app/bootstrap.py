"""`make bootstrap-admin`: create the first Admin in a new environment (AUTH.md §1.5).

An operator command, not app runtime code: like migrations it connects as app_migrator
(DATABASE_MIGRATION_URL). It refuses to run if any Admin exists. The new Admin is
`invited` and becomes active on first sign-in with BOOTSTRAP_ADMIN_EMAIL.

Run: `uv run python -m app.bootstrap` (from backend/).
"""

import json
import sys
import uuid
from typing import Annotated
from zoneinfo import ZoneInfo

import structlog
from pydantic import PositiveInt, SecretStr, StringConstraints, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Connection, create_engine, pool, text

from app.core.config import REPO_ROOT, SettingsError
from app.core.logging import configure_logging

log = structlog.get_logger()

DISPLAY_NAME = "Administrator"  # the Admin can rename themselves later
Email = Annotated[
    str, StringConstraints(strip_whitespace=True, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
]


class BootstrapSettings(BaseSettings):
    """Only what this command needs, so it runs without the API's other settings."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", env_ignore_empty=True,
        extra="ignore", frozen=True,
    )  # fmt: skip
    database_migration_url: SecretStr
    bootstrap_admin_email: Email
    bootstrap_org_name: str | None = None
    org_timezone: ZoneInfo = ZoneInfo("America/New_York")
    invite_expiry_days: PositiveInt = 14


class BootstrapRefusedError(Exception):
    """The environment is not new; `reason` is a fixed code, never PHI."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def load_bootstrap_settings(**overrides: object) -> BootstrapSettings:
    try:
        return BootstrapSettings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        names = sorted({str(err["loc"][0]).upper() for err in exc.errors()})
        raise SettingsError(f"Invalid or missing settings: {', '.join(names)}") from None


def bootstrap_admin(settings: BootstrapSettings) -> tuple[uuid.UUID, uuid.UUID]:
    """Create the first Admin (and the organization, if none). Returns (org_id, user_id)."""
    engine = create_engine(
        settings.database_migration_url.get_secret_value(), poolclass=pool.NullPool
    )
    try:
        with engine.begin() as conn:
            return _create(conn, settings)
    finally:
        engine.dispose()


def _create(conn: Connection, settings: BootstrapSettings) -> tuple[uuid.UUID, uuid.UUID]:
    # Two runs at once: the second waits here, then sees the first one's Admin.
    conn.execute(text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))
    if conn.execute(text("SELECT count(*) FROM users WHERE role = 'admin'")).scalar_one():
        raise BootstrapRefusedError("admin_exists")

    orgs = list(conn.execute(text("SELECT id FROM organizations")).scalars())
    if len(orgs) > 1:
        raise BootstrapRefusedError("several_organizations")
    if orgs:
        org_id: uuid.UUID = orgs[0]
    elif settings.bootstrap_org_name:
        org_id = uuid.uuid4()
        conn.execute(
            text("INSERT INTO organizations (id, name, timezone) VALUES (:id, :name, :tz)"),
            {"id": org_id, "name": settings.bootstrap_org_name, "tz": settings.org_timezone.key},
        )
    else:
        raise BootstrapRefusedError("org_name_missing")

    user_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO users (id, org_id, email, display_name, role, status, invited_at,"
            " invite_expires_at) VALUES (:id, :org_id, :email, :name, 'admin', 'invited',"
            " now(), now() + make_interval(days => :days))"
        ),
        {"id": user_id, "org_id": org_id, "email": settings.bootstrap_admin_email,
         "name": DISPLAY_NAME, "days": settings.invite_expiry_days},
    )  # fmt: skip
    conn.execute(
        text(
            "INSERT INTO audit_log (org_id, actor_type, action, resource, resource_id, detail)"
            " VALUES (:org_id, 'system', 'user.invite', 'user', :user_id, CAST(:detail AS jsonb))"
        ),
        {"org_id": org_id, "user_id": str(user_id),
         "detail": json.dumps({"new_role": "admin", "new_status": "invited"})},
    )  # fmt: skip
    return org_id, user_id


def main() -> int:
    configure_logging("INFO")
    try:
        org_id, user_id = bootstrap_admin(load_bootstrap_settings())
    except SettingsError as exc:
        log.error(str(exc), reason_code="settings")  # names the settings, never values
        return 1
    except BootstrapRefusedError as exc:
        log.error("bootstrap.refused", reason_code=exc.reason)
        return 1
    log.info("bootstrap.admin_invited", org_id=org_id, user_id=user_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
