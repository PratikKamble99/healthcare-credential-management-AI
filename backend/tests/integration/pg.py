"""Shared helpers for the Postgres test container (fixtures live in conftest.py)."""

import uuid
from pathlib import Path
from typing import Any

import psycopg
from alembic import command
from alembic.config import Config
from testcontainers.community.postgres import PostgresContainer

IMAGE = "pgvector/pgvector:0.8.7-pg17-trixie"  # same as compose.yaml
DB_NAME = "hc_test"
# Synthetic credentials for a throwaway container. Role names match production
# (docker/postgres/init/01-roles.sh) because migrations grant to them by name.
SUPERUSER = ("postgres", "test-superuser-pw")
MIGRATOR_LOGIN = ("app_migrator", "test-migrator-pw")
APP_LOGIN = ("app_rw", "test-app-pw")
READER_LOGIN = ("sql_reader", "test-reader-pw")
BYPASS_LOGIN = ("bypass_test", "test-bypass-pw")

ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def url_for(container: PostgresContainer, login: tuple[str, str]) -> str:
    host = container.get_container_host_ip()
    port = container.get_exposed_port(5432)
    return f"postgresql+psycopg://{login[0]}:{login[1]}@{host}:{port}/{DB_NAME}"


def alembic(container: PostgresContainer, action: str, revision: str) -> None:
    """Run `alembic upgrade|downgrade <revision>` as app_migrator."""
    config = Config(str(ALEMBIC_INI))
    config.attributes["url"] = url_for(container, MIGRATOR_LOGIN)
    getattr(command, action)(config, revision)


def insert_employee(
    conn: psycopg.Connection[Any], employee_id: uuid.UUID, org_id: uuid.UUID
) -> None:
    """A synthetic employee (users and documents link to employees by FK)."""
    conn.execute(
        "INSERT INTO employees (id, org_id, first_name, last_name, email, job_role)"
        " VALUES (%s, %s, 'Synthetic', 'Employee', %s, 'Registered Nurse')",
        (employee_id, org_id, f"e{employee_id.hex}@example.com"),
    )


# --- Separate, brand-new databases in the same container (operator commands) -----------


def db_url(container: PostgresContainer, login: tuple[str, str], name: str) -> str:
    return url_for(container, login).replace(f"/{DB_NAME}", f"/{name}")


def superuser_url(container: PostgresContainer, name: str) -> str:
    return container.get_connection_url().replace(f"/{DB_NAME}", f"/{name}")


def db_rows(
    container: PostgresContainer, name: str, sql: str, *params: Any
) -> list[tuple[Any, ...]]:
    """Run `sql` as superuser in database `name`; returns its rows, if any."""
    with psycopg.connect(superuser_url(container, name), autocommit=True) as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def create_migrated_db(container: PostgresContainer) -> str:
    """A new database at the latest migration; returns its name."""
    name = f"fresh_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(f"CREATE DATABASE {name} OWNER {MIGRATOR_LOGIN[0]}")
    db_rows(container, name, "CREATE EXTENSION IF NOT EXISTS vector")
    config = Config(str(ALEMBIC_INI))
    config.attributes["url"] = db_url(container, MIGRATOR_LOGIN, name)
    command.upgrade(config, "head")
    return name


def drop_db(container: PostgresContainer, name: str) -> None:
    with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
        conn.execute(f"DROP DATABASE {name} WITH (FORCE)")
