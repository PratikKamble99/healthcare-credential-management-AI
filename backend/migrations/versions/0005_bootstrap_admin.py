"""Let the bootstrap command create the first organization and Admin [T1.15]

Revision ID: 0005
Revises: 0004

`make bootstrap-admin` runs as app_migrator, like migrations. FORCE RLS filters even the
table owner, so it needs these policies (pattern of migration 0002). They apply to
app_migrator only; the app login (app_rw) gains nothing.
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

UP = """
CREATE POLICY organizations_bootstrap_read ON organizations FOR SELECT TO app_migrator
    USING (true);
CREATE POLICY organizations_bootstrap_insert ON organizations FOR INSERT TO app_migrator
    WITH CHECK (true);
CREATE POLICY users_bootstrap_insert ON users FOR INSERT TO app_migrator
    WITH CHECK (true);
"""

DOWN = """
DROP POLICY users_bootstrap_insert ON users;
DROP POLICY organizations_bootstrap_insert ON organizations;
DROP POLICY organizations_bootstrap_read ON organizations;
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
