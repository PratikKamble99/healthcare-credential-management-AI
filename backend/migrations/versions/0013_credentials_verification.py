"""Credentials, verification runs, checks and field corrections, with RLS [T4.1]

Revision ID: 0013
Revises: 0012

Links are foreign keys that include org_id, so nothing can point into another org. A
credential's (employee, document) pair must match its document's, so a credential can
never be filed under a different employee than the file it came from.

RLS (DATABASE.md §4): HR and system read and write in their org, Compliance Officers read
in their org, a nurse reads only their own rows, Admins see nothing; nobody deletes.
"Own" for a nurse: credentials by employee_id; a run only if its document is visible to
them; a check or correction only if its run is visible to them (the subqueries run under
the caller's own RLS).
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

STAFF = "rls_role() IN ('hr', 'compliance_officer', 'system')"
WRITERS = "org_id = rls_org_id() AND rls_role() IN ('hr', 'system')"


def _rls(table: str, nurse_owns: str) -> str:
    """Forced RLS, policies and grants; table names and conditions are constants."""
    return (
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;\n"
        f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY;\n"
        f"CREATE POLICY {table}_read ON {table} FOR SELECT USING (org_id = rls_org_id()"
        f" AND ({STAFF} OR (rls_role() = 'nurse' AND {nurse_owns})));\n"
        f"CREATE POLICY {table}_insert ON {table} FOR INSERT WITH CHECK ({WRITERS});\n"
        f"CREATE POLICY {table}_update ON {table} FOR UPDATE USING ({WRITERS})"
        f" WITH CHECK ({WRITERS});\n"
        f"GRANT SELECT, INSERT, UPDATE ON {table} TO app_rw;\n"
    )


DOCUMENT_KEYS = """
ALTER TABLE documents ADD CONSTRAINT uq_documents_org_id UNIQUE (org_id, id);
ALTER TABLE documents
    ADD CONSTRAINT uq_documents_org_employee_id UNIQUE (org_id, employee_id, id);
"""

CREDENTIALS = """
CREATE TABLE credentials (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    employee_id uuid NOT NULL,
    document_id uuid NOT NULL,
    credential_type text NOT NULL,
    license_number_enc bytea,
    license_number_hash bytea,  -- keyed hash, for duplicate lookups without decrypting
    issuing_state text,
    holder_name text,
    issue_date date,
    expiry_date date,
    field_confidence jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'pending',
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_credentials_org_id UNIQUE (org_id, id),
    CONSTRAINT uq_credentials_document UNIQUE (document_id),
    CONSTRAINT fk_credentials_document FOREIGN KEY (org_id, employee_id, document_id)
        REFERENCES documents (org_id, employee_id, id),
    CONSTRAINT ck_credentials_status CHECK (status IN
        ('pending', 'verified', 'failed', 'needs_review', 'expired', 'rejected'))
);
CREATE INDEX ix_credentials_org_expiry ON credentials (org_id, expiry_date);
CREATE INDEX ix_credentials_org_license_hash ON credentials (org_id, license_number_hash);
"""

RUNS = """
CREATE TABLE verification_runs (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    document_id uuid NOT NULL,
    credential_id uuid,
    thread_id text NOT NULL,
    graph_version text NOT NULL,
    status text NOT NULL DEFAULT 'queued',
    verdict text,
    summary text,
    model_versions jsonb NOT NULL DEFAULT '{}',
    prompt_versions jsonb NOT NULL DEFAULT '{}',
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CONSTRAINT uq_verification_runs_org_id UNIQUE (org_id, id),
    CONSTRAINT uq_verification_runs_thread_id UNIQUE (thread_id),
    CONSTRAINT fk_verification_runs_document
        FOREIGN KEY (org_id, document_id) REFERENCES documents (org_id, id),
    CONSTRAINT fk_verification_runs_credential
        FOREIGN KEY (org_id, credential_id) REFERENCES credentials (org_id, id),
    CONSTRAINT ck_verification_runs_status CHECK (status IN
        ('queued', 'running', 'awaiting_review', 'completed', 'failed_system')),
    CONSTRAINT ck_verification_runs_verdict CHECK (verdict IN
        ('pass', 'fail', 'needs_review', 'rejected'))
);
CREATE INDEX ix_verification_runs_org_status ON verification_runs (org_id, status);
CREATE INDEX ix_verification_runs_org_document ON verification_runs (org_id, document_id);
"""

CHECKS = """
CREATE TABLE verification_checks (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL,
    org_id uuid NOT NULL REFERENCES organizations (id),
    check_name text NOT NULL,
    source text NOT NULL,
    result text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_verification_checks_run
        FOREIGN KEY (org_id, run_id) REFERENCES verification_runs (org_id, id),
    CONSTRAINT ck_verification_checks_source CHECK (source IN ('rules', 'gov_api', 'internal')),
    CONSTRAINT ck_verification_checks_result
        CHECK (result IN ('pass', 'warn', 'fail', 'unknown'))
);
CREATE INDEX ix_verification_checks_org_run ON verification_checks (org_id, run_id);
"""

CORRECTIONS = """
CREATE TABLE field_corrections (
    id uuid PRIMARY KEY,
    run_id uuid NOT NULL,
    org_id uuid NOT NULL REFERENCES organizations (id),
    field text NOT NULL,
    original_value_enc bytea,
    new_value_enc bytea,
    corrected_by uuid NOT NULL REFERENCES users (id),
    corrected_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_field_corrections_run
        FOREIGN KEY (org_id, run_id) REFERENCES verification_runs (org_id, id)
);
CREATE INDEX ix_field_corrections_org_run ON field_corrections (org_id, run_id);
"""

VISIBLE_RUN = "EXISTS (SELECT 1 FROM verification_runs r WHERE r.id = {table}.run_id)"

UP = (
    DOCUMENT_KEYS
    + CREDENTIALS
    + _rls("credentials", "employee_id = rls_employee_id()")
    + RUNS
    + _rls(
        "verification_runs",
        "EXISTS (SELECT 1 FROM documents d WHERE d.id = verification_runs.document_id)",
    )
    + CHECKS
    + _rls("verification_checks", VISIBLE_RUN.format(table="verification_checks"))
    + CORRECTIONS
    + _rls("field_corrections", VISIBLE_RUN.format(table="field_corrections"))
)

DOWN = """
DROP TABLE field_corrections;
DROP TABLE verification_checks;
DROP TABLE verification_runs;
DROP TABLE credentials;
ALTER TABLE documents DROP CONSTRAINT uq_documents_org_employee_id;
ALTER TABLE documents DROP CONSTRAINT uq_documents_org_id;
"""


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
