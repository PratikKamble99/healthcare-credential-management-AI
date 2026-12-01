"""Job queue tables and outbox dispatch lookup [T1.9]

Revision ID: 0003
Revises: 0002

Procrastinate's schema is copied verbatim from the pinned library version
(`migrations/sql/procrastinate_3_12_0_schema.sql`), so a library upgrade cannot change
what this migration does. Upgrading Procrastinate needs a new migration that applies its
delta files. Its tables have no org column and no RLS: job arguments hold IDs only.

`outbox_pending_orgs()` lets the dispatcher find which orgs have pending outbox rows
(org IDs only, never payloads). It then reads each org's rows in a normal RLS session
as role `system`.
"""

from pathlib import Path

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

PROCRASTINATE_SCHEMA = Path(__file__).parents[1] / "sql" / "procrastinate_3_12_0_schema.sql"

GRANTS = """
GRANT SELECT, INSERT, UPDATE, DELETE ON procrastinate_jobs, procrastinate_workers,
    procrastinate_periodic_defers, procrastinate_events TO app_rw;
GRANT USAGE ON SEQUENCE procrastinate_jobs_id_seq, procrastinate_periodic_defers_id_seq,
    procrastinate_events_id_seq TO app_rw;
"""

PENDING_ORGS = """
CREATE POLICY outbox_dispatch_scan ON outbox FOR SELECT TO app_migrator USING (true);
CREATE FUNCTION outbox_pending_orgs(p_max_attempts integer)
RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT DISTINCT org_id FROM outbox
    WHERE dispatched_at IS NULL AND attempts < p_max_attempts
$$;
REVOKE ALL ON FUNCTION outbox_pending_orgs(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION outbox_pending_orgs(integer) TO app_rw;
"""

DOWN = """
DROP FUNCTION outbox_pending_orgs(integer);
DROP POLICY outbox_dispatch_scan ON outbox;
DROP TABLE procrastinate_events, procrastinate_periodic_defers, procrastinate_jobs,
    procrastinate_workers CASCADE;
DO $$
DECLARE f regprocedure;
BEGIN
    FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
             WHERE p.proname LIKE 'procrastinate!_%' ESCAPE '!'
               AND p.pronamespace = 'public'::regnamespace
    LOOP
        EXECUTE 'DROP FUNCTION ' || f;
    END LOOP;
END
$$;
DROP TYPE procrastinate_job_to_defer_v2, procrastinate_lock_mode,
    procrastinate_job_event_type, procrastinate_job_status;
"""


def _run_raw(sql: str) -> None:
    # Through the driver directly: the vendored SQL contains `%` (RAISE formats), which
    # SQLAlchemy/psycopg parameter handling would try to interpret.
    op.get_bind().connection.driver_connection.execute(sql)  # type: ignore[union-attr]


def upgrade() -> None:
    _run_raw(PROCRASTINATE_SCHEMA.read_text(encoding="utf-8"))
    _run_raw(GRANTS)
    _run_raw(PENDING_ORGS)


def downgrade() -> None:
    _run_raw(DOWN)
