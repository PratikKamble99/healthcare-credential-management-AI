"""Let the housekeeping job delete sent outbox rows [T1.24]

Revision ID: 0009
Revises: 0008

`housekeeping_org_ids()` lists org IDs (nothing else) so the job can open one RLS session
per org as `system`, like `outbox_pending_orgs()`. `system` may delete only outbox rows
that were already sent, in its own org; unsent rows (including given-up ones) stay.
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

UP = """
CREATE FUNCTION housekeeping_org_ids()
RETURNS SETOF uuid
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$ SELECT id FROM organizations $$;
REVOKE ALL ON FUNCTION housekeeping_org_ids() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION housekeeping_org_ids() TO app_rw;
CREATE POLICY outbox_system_purge ON outbox FOR DELETE
    USING (org_id = rls_org_id() AND rls_role() = 'system' AND dispatched_at IS NOT NULL);
GRANT DELETE ON outbox TO app_rw;
"""

DOWN = """
REVOKE DELETE ON outbox FROM app_rw;
DROP POLICY outbox_system_purge ON outbox;
DROP FUNCTION housekeeping_org_ids();
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
