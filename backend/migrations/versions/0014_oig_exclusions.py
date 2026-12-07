"""OIG exclusion list (LEIE) copy [T4.7]

Revision ID: 0014
Revises: 0013

Public government data that belongs to no org. Only the `system` principal (the loader
job and the verification worker) reads or writes it; every other role sees nothing.
No date of birth or address is stored.
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

UPGRADE = """
CREATE TABLE oig_exclusions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    last_name text,
    first_name text,
    middle_name text,
    npi text,
    state text,
    excl_type text,
    excl_date date,
    loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_oig_exclusions_npi ON oig_exclusions (npi) WHERE npi IS NOT NULL;
CREATE INDEX ix_oig_exclusions_last_name ON oig_exclusions (lower(last_name));

ALTER TABLE oig_exclusions ENABLE ROW LEVEL SECURITY;
ALTER TABLE oig_exclusions FORCE ROW LEVEL SECURITY;
CREATE POLICY oig_exclusions_system ON oig_exclusions
    USING (rls_role() = 'system') WITH CHECK (rls_role() = 'system');
GRANT SELECT, INSERT, DELETE ON oig_exclusions TO app_rw;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute("DROP TABLE oig_exclusions")
