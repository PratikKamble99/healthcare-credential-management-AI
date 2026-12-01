"""Let the expiry job delete idempotency keys [T1.12]

Revision ID: 0004
Revises: 0003

A DELETE with a WHERE clause only removes rows that also pass a SELECT policy, and
`system` had none, so the expiry job would have deleted nothing (found by the RLS suite).
`system` may now see, and delete, only keys older than 24 hours in its org: never live
keys or their stored responses.
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

EXPIRED = (
    "org_id = rls_org_id() AND rls_role() = 'system' AND created_at < now() - interval '24 hours'"
)

UP = f"""
DROP POLICY idempotency_keys_system_expire ON idempotency_keys;
CREATE POLICY idempotency_keys_system_expire ON idempotency_keys FOR DELETE USING ({EXPIRED});
CREATE POLICY idempotency_keys_system_read_expired ON idempotency_keys FOR SELECT
    USING ({EXPIRED});
"""

DOWN = """
DROP POLICY idempotency_keys_system_read_expired ON idempotency_keys;
DROP POLICY idempotency_keys_system_expire ON idempotency_keys;
CREATE POLICY idempotency_keys_system_expire ON idempotency_keys FOR DELETE
    USING (org_id = rls_org_id() AND rls_role() = 'system');
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
