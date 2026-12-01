"""Block TRUNCATE on audit_log [T1.23]

Revision ID: 0008
Revises: 0007

RLS and the missing grants stop UPDATE and DELETE, but TRUNCATE ignores RLS, so the table
owner (app_migrator) could still empty the audit trail. This trigger refuses it for
everyone. The owner or a superuser can still drop or disable the trigger, but only with a
deliberate DDL step: this guards against accidents and casual tampering.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

UP = """
CREATE FUNCTION audit_log_refuse_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_log is append-only: TRUNCATE is not allowed'
        USING ERRCODE = 'insufficient_privilege';
END
$$;
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_refuse_truncate();
"""

DOWN = """
DROP TRIGGER audit_log_no_truncate ON audit_log;
DROP FUNCTION audit_log_refuse_truncate();
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
