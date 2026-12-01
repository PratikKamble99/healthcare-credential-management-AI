"""Core platform tables, RLS helpers, policies and grants [T1.5]

Revision ID: 0001
Revises:

Tables: organizations, roles, users, feature_flags, audit_log, outbox, idempotency_keys.
Login roles (app_migrator, app_rw, sql_reader) are created outside migrations
(docker/postgres/init locally); this file only grants. Every org-scoped table has RLS
enabled and FORCED, so even the owner is filtered. A missing RLS value reads as NULL,
which matches no rows (fail closed).
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

RLS_HELPERS = """
CREATE FUNCTION rls_org_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT NULLIF(current_setting('app.org_id', true), '')::uuid $$;
CREATE FUNCTION rls_role() RETURNS text LANGUAGE sql STABLE
    AS $$ SELECT NULLIF(current_setting('app.role', true), '') $$;
CREATE FUNCTION rls_user_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT NULLIF(current_setting('app.user_id', true), '')::uuid $$;
CREATE FUNCTION rls_employee_id() RETURNS uuid LANGUAGE sql STABLE
    AS $$ SELECT NULLIF(current_setting('app.employee_id', true), '')::uuid $$;
"""

ORGANIZATIONS = """
CREATE TABLE organizations (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    timezone text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE organizations FORCE ROW LEVEL SECURITY;
CREATE POLICY organizations_read_own ON organizations FOR SELECT
    USING (id = rls_org_id());
GRANT SELECT ON organizations TO app_rw;
"""

ROLES = """
CREATE TABLE roles (
    name text PRIMARY KEY,
    description text NOT NULL
);
INSERT INTO roles (name, description) VALUES
    ('hr', 'Onboarding, document upload, extraction review, org questions'),
    ('nurse', 'Own credentials, policy questions'),
    ('compliance_officer', 'Policies, failed verifications, compliance questions, reports'),
    ('admin', 'User accounts and roles only; no access to credential data');
-- Shared reference data with no org column: readable by the app, not RLS-scoped.
GRANT SELECT ON roles TO app_rw;
"""

USERS = """
CREATE TABLE users (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    email text NOT NULL,
    display_name text NOT NULL,
    role text NOT NULL REFERENCES roles (name),
    status text NOT NULL,
    idp_issuer text,
    idp_subject text,
    employee_id uuid,  -- FK to employees is added with that table (T2.1)
    invited_by uuid REFERENCES users (id),  -- NULL only for the bootstrap Admin
    invited_at timestamptz NOT NULL,
    invite_expires_at timestamptz NOT NULL,
    activated_at timestamptz,
    deactivated_at timestamptz,
    deactivated_by uuid REFERENCES users (id),
    deactivation_reason text,
    last_login_at timestamptz,
    version integer NOT NULL DEFAULT 1,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_users_status CHECK (status IN ('invited', 'active', 'expired', 'deactivated')),
    CONSTRAINT ck_users_idp_pair CHECK ((idp_issuer IS NULL) = (idp_subject IS NULL)),
    CONSTRAINT ck_users_active_has_identity CHECK (status <> 'active' OR idp_subject IS NOT NULL),
    CONSTRAINT ck_users_nurse_has_employee CHECK (role <> 'nurse' OR employee_id IS NOT NULL)
);
-- First sign-in matches email case-insensitively (AUTH.md §1.3).
CREATE UNIQUE INDEX uq_users_org_email ON users (org_id, lower(email));
CREATE UNIQUE INDEX uq_users_issuer_subject ON users (idp_issuer, idp_subject);
CREATE UNIQUE INDEX uq_users_employee_id ON users (employee_id);
CREATE INDEX ix_users_org_role_status ON users (org_id, role, status);
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
ALTER TABLE users FORCE ROW LEVEL SECURITY;
-- Admin and system read the org; everyone else reads only their own row.
CREATE POLICY users_read ON users FOR SELECT
    USING (org_id = rls_org_id()
           AND (rls_role() IN ('admin', 'system') OR id = rls_user_id()));
CREATE POLICY users_admin_insert ON users FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() = 'admin');
CREATE POLICY users_admin_update ON users FOR UPDATE
    USING (org_id = rls_org_id() AND rls_role() = 'admin')
    WITH CHECK (org_id = rls_org_id() AND rls_role() = 'admin');
GRANT SELECT, INSERT, UPDATE ON users TO app_rw;
"""

FEATURE_FLAGS = """
CREATE TABLE feature_flags (
    org_id uuid NOT NULL REFERENCES organizations (id),
    key text NOT NULL,
    enabled boolean NOT NULL DEFAULT false,
    roles text[] NOT NULL DEFAULT '{}',
    user_ids uuid[] NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, key)
);
ALTER TABLE feature_flags ENABLE ROW LEVEL SECURITY;
ALTER TABLE feature_flags FORCE ROW LEVEL SECURITY;
CREATE POLICY feature_flags_read ON feature_flags FOR SELECT
    USING (org_id = rls_org_id());
CREATE POLICY feature_flags_admin_insert ON feature_flags FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() = 'admin');
CREATE POLICY feature_flags_admin_update ON feature_flags FOR UPDATE
    USING (org_id = rls_org_id() AND rls_role() = 'admin')
    WITH CHECK (org_id = rls_org_id() AND rls_role() = 'admin');
GRANT SELECT, INSERT, UPDATE ON feature_flags TO app_rw;
"""

AUDIT_LOG = """
CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    user_id uuid,
    actor_type text NOT NULL,
    action text NOT NULL,
    resource text NOT NULL,
    resource_id text,
    detail jsonb NOT NULL DEFAULT '{}',
    request_id text,
    at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_audit_log_actor_type CHECK (actor_type IN ('user', 'system'))
);
CREATE INDEX ix_audit_log_org_at ON audit_log (org_id, at);
ALTER TABLE audit_log ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
-- Append-only: insert and read policies only, and no UPDATE/DELETE grants.
CREATE POLICY audit_log_insert ON audit_log FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() IS NOT NULL);
-- Compliance reads the org's trail; Admins read only user-administration events.
CREATE POLICY audit_log_read ON audit_log FOR SELECT
    USING (org_id = rls_org_id()
           AND (rls_role() = 'compliance_officer'
                OR (rls_role() = 'admin' AND resource = 'user')));
GRANT SELECT, INSERT ON audit_log TO app_rw;
"""

OUTBOX = """
CREATE TABLE outbox (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    kind text NOT NULL,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    dispatched_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    last_error text
);
CREATE INDEX ix_outbox_pending ON outbox (created_at) WHERE dispatched_at IS NULL;
ALTER TABLE outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE outbox FORCE ROW LEVEL SECURITY;
-- Any principal writes events in its own transaction; only the dispatcher reads them.
CREATE POLICY outbox_insert ON outbox FOR INSERT
    WITH CHECK (org_id = rls_org_id() AND rls_role() IS NOT NULL);
CREATE POLICY outbox_system_read ON outbox FOR SELECT
    USING (org_id = rls_org_id() AND rls_role() = 'system');
CREATE POLICY outbox_system_update ON outbox FOR UPDATE
    USING (org_id = rls_org_id() AND rls_role() = 'system')
    WITH CHECK (org_id = rls_org_id() AND rls_role() = 'system');
GRANT SELECT, INSERT, UPDATE ON outbox TO app_rw;
"""

IDEMPOTENCY_KEYS = """
CREATE TABLE idempotency_keys (
    org_id uuid NOT NULL REFERENCES organizations (id),
    user_id uuid NOT NULL,
    key text NOT NULL,
    endpoint text NOT NULL,
    request_hash text NOT NULL,
    response jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (org_id, user_id, key)
);
CREATE INDEX ix_idempotency_keys_created_at ON idempotency_keys (created_at);
ALTER TABLE idempotency_keys ENABLE ROW LEVEL SECURITY;
ALTER TABLE idempotency_keys FORCE ROW LEVEL SECURITY;
CREATE POLICY idempotency_keys_own ON idempotency_keys FOR ALL
    USING (org_id = rls_org_id() AND user_id = rls_user_id())
    WITH CHECK (org_id = rls_org_id() AND user_id = rls_user_id());
-- The expiry job (system) removes keys older than 24 hours.
CREATE POLICY idempotency_keys_system_expire ON idempotency_keys FOR DELETE
    USING (org_id = rls_org_id() AND rls_role() = 'system');
GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_keys TO app_rw;
"""

DOWN = """
DROP TABLE idempotency_keys;
DROP TABLE outbox;
DROP TABLE audit_log;
DROP TABLE feature_flags;
DROP TABLE users;
DROP TABLE roles;
DROP TABLE organizations;
DROP FUNCTION rls_employee_id();
DROP FUNCTION rls_user_id();
DROP FUNCTION rls_role();
DROP FUNCTION rls_org_id();
"""


def upgrade() -> None:
    for statement in (
        RLS_HELPERS,
        ORGANIZATIONS,
        ROLES,
        USERS,
        FEATURE_FLAGS,
        AUDIT_LOG,
        OUTBOX,
        IDEMPOTENCY_KEYS,
    ):
        op.execute(statement)


def downgrade() -> None:
    op.execute(DOWN)
