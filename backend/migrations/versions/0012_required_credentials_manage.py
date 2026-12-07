"""Compliance Officers maintain required credentials [T2.11]

Revision ID: 0012
Revises: 0011

A job role's list is replaced as a whole (delete, then insert), so a Compliance Officer
may insert and delete rows in their own org. Nobody else gains write access.
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

CO = "org_id = rls_org_id() AND rls_role() = 'compliance_officer'"

UP = f"""
CREATE POLICY required_credentials_co_insert ON required_credentials FOR INSERT
    WITH CHECK ({CO});
CREATE POLICY required_credentials_co_delete ON required_credentials FOR DELETE USING ({CO});
GRANT INSERT, DELETE ON required_credentials TO app_rw;
"""

DOWN = """
REVOKE INSERT, DELETE ON required_credentials FROM app_rw;
DROP POLICY required_credentials_co_delete ON required_credentials;
DROP POLICY required_credentials_co_insert ON required_credentials;
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
