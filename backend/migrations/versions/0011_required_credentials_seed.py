"""Let `make seed` insert required credentials [T2.3]

Revision ID: 0011
Revises: 0010

`make seed` runs as app_migrator, which FORCE RLS filters like everyone else. This policy
applies to app_migrator only (pattern of `employees_seed_insert`); the app gains nothing.
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY required_credentials_seed_insert ON required_credentials"
        " FOR INSERT TO app_migrator WITH CHECK (true)"
    )


def downgrade() -> None:
    op.execute("DROP POLICY required_credentials_seed_insert ON required_credentials")
