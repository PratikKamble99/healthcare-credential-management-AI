# ruff: noqa: E501  # the library's SQL is copied verbatim, long lines included
"""LangGraph checkpoint tables inside the RLS boundary [T1.18, ADR-027]

Revision ID: 0006
Revises: 0005

The tables are created from a copy of langgraph-checkpoint-postgres 3.2.1's own
migrations (CHECKPOINTER_MIGRATIONS, kept verbatim so a test can compare it with the
installed library), and every version is recorded in checkpoint_migrations, so the
library's setup() has nothing left to do. Its `CREATE INDEX CONCURRENTLY` cannot run in a
migration transaction; the tables are empty, so the indexes are built plainly.

Then, on the library's tables:
- `org_id` defaults to the session's RLS org; with no RLS context it is NULL and the
  library's INSERT fails (fail closed). The library never needs to know about it.
- FORCE RLS with one policy per table (`rls_checkpoint_visible`): same org always;
  `system` sees the org; a chat thread `chat:<user_id>:<session_id>` only its user;
  other threads (verification, report) HR and Compliance Officers; Admins nothing.

ponytail: custom RLS on vendor tables — re-verify on every checkpointer upgrade
(tests/integration/test_checkpoint.py fails when the library's migrations change).
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

# Verbatim from langgraph.checkpoint.postgres.base.MIGRATIONS (3.2.1).
CHECKPOINTER_MIGRATIONS = [
    """CREATE TABLE IF NOT EXISTS checkpoint_migrations (
    v INTEGER PRIMARY KEY
);""",
    """CREATE TABLE IF NOT EXISTS checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    type TEXT,
    checkpoint JSONB NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{}',
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);""",
    """CREATE TABLE IF NOT EXISTS checkpoint_blobs (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL,
    version TEXT NOT NULL,
    type TEXT NOT NULL,
    blob BYTEA,
    PRIMARY KEY (thread_id, checkpoint_ns, channel, version)
);""",
    """CREATE TABLE IF NOT EXISTS checkpoint_writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL DEFAULT '',
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    type TEXT,
    blob BYTEA NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);""",
    "ALTER TABLE checkpoint_blobs ALTER COLUMN blob DROP not null;",
    "SELECT 1;",
    """
    CREATE INDEX CONCURRENTLY IF NOT EXISTS checkpoints_thread_id_idx ON checkpoints(thread_id);
    """,
    """
    CREATE INDEX CONCURRENTLY IF NOT EXISTS checkpoint_blobs_thread_id_idx ON checkpoint_blobs(thread_id);
    """,
    """
    CREATE INDEX CONCURRENTLY IF NOT EXISTS checkpoint_writes_thread_id_idx ON checkpoint_writes(thread_id);
    """,
    """ALTER TABLE checkpoint_writes ADD COLUMN IF NOT EXISTS task_path TEXT NOT NULL DEFAULT '';""",
]  # fmt: skip

TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")

VISIBLE = """
CREATE FUNCTION rls_checkpoint_visible(p_org_id uuid, p_thread_id text)
RETURNS boolean LANGUAGE sql STABLE
AS $$
    SELECT p_org_id = rls_org_id() AND CASE
        WHEN rls_role() = 'system' THEN true
        WHEN p_thread_id LIKE 'chat:%' THEN
            rls_role() IN ('hr', 'nurse', 'compliance_officer')
            AND p_thread_id LIKE 'chat:' || rls_user_id()::text || ':%'
        ELSE rls_role() IN ('hr', 'compliance_officer')
    END
$$;
"""


def _scope(table: str) -> str:
    return f"""
ALTER TABLE {table} ADD COLUMN org_id uuid NOT NULL DEFAULT rls_org_id();
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
CREATE POLICY {table}_scoped ON {table} FOR ALL
    USING (rls_checkpoint_visible(org_id, thread_id))
    WITH CHECK (rls_checkpoint_visible(org_id, thread_id));
GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO app_rw;
"""


def _run_raw(sql: str) -> None:
    # Through the driver: `LIKE 'chat:%'` would be read as a parameter placeholder.
    op.get_bind().connection.driver_connection.execute(sql)  # type: ignore[union-attr]


def upgrade() -> None:
    for version, sql in enumerate(CHECKPOINTER_MIGRATIONS):
        _run_raw(sql.replace("CONCURRENTLY ", ""))
        _run_raw(f"INSERT INTO checkpoint_migrations (v) VALUES ({version:d})")  # noqa: S608  # int
    _run_raw("GRANT SELECT ON checkpoint_migrations TO app_rw")
    _run_raw(VISIBLE)
    for table in TABLES:
        _run_raw(_scope(table))


def downgrade() -> None:
    _run_raw(
        "DROP TABLE checkpoint_writes, checkpoint_blobs, checkpoints, checkpoint_migrations;"
        " DROP FUNCTION rls_checkpoint_visible(uuid, text);"
    )
