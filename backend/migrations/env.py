"""Alembic environment. Migrations are plain SQL run as app_migrator (DATABASE.md §5, §8)."""

from alembic import context
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, pool

from app.core.config import REPO_ROOT


class MigrationSettings(BaseSettings):
    """Only what migrations need, so they run without the API's other settings."""

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )
    database_migration_url: SecretStr


def _url() -> str:
    # Tests pass the URL in `attributes` (not the ini) so passwords never hit configparser.
    url = context.config.attributes.get("url")
    if isinstance(url, str):
        return url
    return MigrationSettings().database_migration_url.get_secret_value()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) migrations are not supported.")
run_migrations_online()
