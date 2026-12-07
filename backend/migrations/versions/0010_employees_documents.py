"""Employees, required credentials and documents, with RLS [T2.1]

Revision ID: 0010
Revises: 0009

Links to an employee are foreign keys on (org_id, employee_id), so the database refuses
a link to an employee in another org, as well as one that does not exist.

A local database seeded before this revision links the demo nurse to an employee that
does not exist yet, so adding `fk_users_employee` fails there. Reset it:
`docker compose down -v`, then `make migrate` and `make seed`.
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

EMPLOYEES = """
CREATE TABLE employees (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    first_name text NOT NULL,
    last_name text NOT NULL,
    email text NOT NULL,
    phone_enc bytea,
    job_role text NOT NULL,
    department text,
    npi text,
    hire_date date,
    status text NOT NULL DEFAULT 'onboarding',
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_employees_org_id UNIQUE (org_id, id),  -- target of the (org, employee) FKs
    CONSTRAINT ck_employees_status CHECK (status IN ('onboarding', 'active', 'inactive'))
);
CREATE UNIQUE INDEX uq_employees_org_email ON employees (org_id, lower(email));
ALTER TABLE employees ENABLE ROW LEVEL SECURITY;
ALTER TABLE employees FORCE ROW LEVEL SECURITY;
-- HR, CO, Admin and system read the org (the Admin API returns name, job role and
-- department only); a nurse reads only their own employee row.
CREATE POLICY employees_read ON employees FOR SELECT
    USING (org_id = rls_org_id()
           AND (rls_role() IN ('hr', 'compliance_officer', 'admin', 'system')
                OR (rls_role() = 'nurse' AND id = rls_employee_id())));
CREATE POLICY employees_insert ON employees FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'));
CREATE POLICY employees_update ON employees FOR UPDATE
    USING (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'))
    WITH CHECK (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'));
-- `make seed` (app_migrator) inserts the demo nurse's employee.
CREATE POLICY employees_seed_insert ON employees FOR INSERT TO app_migrator WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE ON employees TO app_rw;

ALTER TABLE users ADD CONSTRAINT fk_users_employee
    FOREIGN KEY (org_id, employee_id) REFERENCES employees (org_id, id);
"""

REQUIRED_CREDENTIALS = """
CREATE TABLE required_credentials (
    org_id uuid NOT NULL REFERENCES organizations (id),
    job_role text NOT NULL,
    credential_type text NOT NULL,
    registry_check boolean NOT NULL DEFAULT false,
    PRIMARY KEY (org_id, job_role, credential_type)
);
ALTER TABLE required_credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE required_credentials FORCE ROW LEVEL SECURITY;
-- Read-only for the app until T2.3 decides who maintains it. Admins see no credential data.
CREATE POLICY required_credentials_read ON required_credentials FOR SELECT
    USING (org_id = rls_org_id()
           AND rls_role() IN ('hr', 'nurse', 'compliance_officer', 'system'));
GRANT SELECT ON required_credentials TO app_rw;
"""

DOCUMENTS = """
CREATE TABLE documents (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    employee_id uuid NOT NULL,
    uploaded_by uuid NOT NULL REFERENCES users (id),
    doc_type text NOT NULL,
    storage_key text NOT NULL,
    sha256 text NOT NULL,
    mime_type text NOT NULL,
    size_bytes bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT fk_documents_employee
        FOREIGN KEY (org_id, employee_id) REFERENCES employees (org_id, id)
);
CREATE INDEX ix_documents_org_sha256 ON documents (org_id, sha256);
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY documents_read ON documents FOR SELECT
    USING (org_id = rls_org_id()
           AND (rls_role() IN ('hr', 'compliance_officer', 'system')
                OR (rls_role() = 'nurse' AND employee_id = rls_employee_id())));
CREATE POLICY documents_insert ON documents FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'));
CREATE POLICY documents_update ON documents FOR UPDATE
    USING (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'))
    WITH CHECK (org_id = rls_org_id() AND rls_role() IN ('hr', 'system'));
GRANT SELECT, INSERT, UPDATE ON documents TO app_rw;
"""

DOWN = """
DROP TABLE documents;
DROP TABLE required_credentials;
ALTER TABLE users DROP CONSTRAINT fk_users_employee;
DROP TABLE employees;
"""


def upgrade() -> None:
    op.execute(EMPLOYEES)
    op.execute(REQUIRED_CREDENTIALS)
    op.execute(DOCUMENTS)


def downgrade() -> None:
    op.execute(DOWN)
