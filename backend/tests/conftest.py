import asyncio
import io
import json
import logging
import sys
from collections.abc import Callable, Iterator, Mapping

import psycopg
import pytest
from pydantic import SecretStr
from testcontainers.community.postgres import PostgresContainer

from app.core.config import Settings, load_settings
from tests.integration.pg import (
    APP_LOGIN,
    BYPASS_LOGIN,
    DB_NAME,
    IMAGE,
    MIGRATOR_LOGIN,
    READER_LOGIN,
    SUPERUSER,
    alembic,
    create_migrated_db,
    drop_db,
    url_for,
)

LogReader = Callable[[], list[dict[str, object]]]


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, Callable[[], asyncio.AbstractEventLoop]]:
    # psycopg's async mode cannot run on Windows' default Proactor event loop.
    if sys.platform == "win32":
        return {"selector": asyncio.SelectorEventLoop}
    return {"default": asyncio.new_event_loop}


@pytest.fixture
def capture_logs() -> Callable[[], LogReader]:
    """Call after building the app: redirects its JSON log handler to a buffer and returns
    a reader for the parsed lines (independent of pytest's stdout capture timing)."""

    def start() -> LogReader:
        buffer = io.StringIO()
        handler = logging.getLogger().handlers[0]
        assert isinstance(handler, logging.StreamHandler)
        handler.setStream(buffer)
        return lambda: [json.loads(line) for line in buffer.getvalue().splitlines() if line]

    return start


# Synthetic field-encryption key: base64 of the 32 bytes b"synthetic-test-key-32-bytes-long".
TEST_FIELD_KEY = "c3ludGhldGljLXRlc3Qta2V5LTMyLWJ5dGVzLWxvbmc="
# Synthetic hash key: base64 of b"synthetic-test-hash-key-32-bytes".
TEST_HASH_KEY = "c3ludGhldGljLXRlc3QtaGFzaC1rZXktMzItYnl0ZXM="


def make_settings() -> Settings:
    """Valid test settings, independent of the developer's .env. Synthetic values only."""
    return load_settings(
        _env_file=None,
        app_env="test",
        database_url="postgresql+psycopg://app_rw:test-pw@localhost:5432/test",
        oidc_issuer_url="http://localhost:8080/realms/test",
        oidc_audience="test-api",
        oidc_client_id="test-web",
        field_encryption_local_key=TEST_FIELD_KEY,
        field_hash_key=TEST_HASH_KEY,
    )


@pytest.fixture
def settings() -> Settings:
    return make_settings()


# --- Real Postgres (same pgvector image as compose.yaml). Needs Docker. -----------------


@pytest.fixture(scope="session")
def postgres() -> Iterator[PostgresContainer]:
    with PostgresContainer(
        IMAGE, username=SUPERUSER[0], password=SUPERUSER[1], dbname=DB_NAME, driver=None
    ) as container:
        # Same setup as docker/postgres/init/01-roles.sh.
        with psycopg.connect(container.get_connection_url(), autocommit=True) as conn:
            for name, password in (MIGRATOR_LOGIN, APP_LOGIN, READER_LOGIN, BYPASS_LOGIN):
                conn.execute(f"CREATE ROLE {name} LOGIN PASSWORD '{password}'")
            conn.execute(f"ALTER ROLE {BYPASS_LOGIN[0]} BYPASSRLS")
            conn.execute(f"ALTER DATABASE {DB_NAME} OWNER TO {MIGRATOR_LOGIN[0]}")
            conn.execute(f"REVOKE ALL ON DATABASE {DB_NAME} FROM PUBLIC")
            conn.execute(
                f"GRANT CONNECT ON DATABASE {DB_NAME} TO "
                f"{MIGRATOR_LOGIN[0]}, {APP_LOGIN[0]}, {READER_LOGIN[0]}, {BYPASS_LOGIN[0]}"
            )
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        yield container


@pytest.fixture(scope="session")
def migrated(postgres: PostgresContainer) -> PostgresContainer:
    """Schema at the latest migration."""
    alembic(postgres, "upgrade", "head")
    return postgres


@pytest.fixture
def fresh_db(postgres: PostgresContainer) -> Iterator[str]:
    """A brand-new, migrated, empty database in the same container; yields its name."""
    name = create_migrated_db(postgres)
    yield name
    drop_db(postgres, name)


@pytest.fixture
def db_settings(settings: Settings, postgres: PostgresContainer) -> Settings:
    return settings.model_copy(update={"database_url": SecretStr(url_for(postgres, APP_LOGIN))})
