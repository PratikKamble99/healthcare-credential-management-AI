"""DATABASE.md §8: upgrade from empty, and downgrade then upgrade again."""

import psycopg
from testcontainers.community.postgres import PostgresContainer

from tests.integration.pg import alembic


def tables(container: PostgresContainer) -> set[str]:
    with psycopg.connect(container.get_connection_url()) as conn:
        rows = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
            " AND tablename <> 'alembic_version' AND tablename <> 'rls_probe'"
        ).fetchall()
    return {row[0] for row in rows}


def test_downgrade_to_empty_then_upgrade_again(migrated: PostgresContainer) -> None:
    at_head = tables(migrated)
    assert "users" in at_head

    alembic(migrated, "downgrade", "base")
    assert tables(migrated) == set()

    alembic(migrated, "upgrade", "head")
    assert tables(migrated) == at_head
