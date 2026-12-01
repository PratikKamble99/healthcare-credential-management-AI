"""Sign-in lookups that run before any RLS context exists [T1.6]

Revision ID: 0002
Revises: 0001

Sign-in must find the user before their org is known, but every table has forced RLS.
These SECURITY DEFINER functions run as their owner (app_migrator) and return only what
sign-in needs. Policies limited `TO app_migrator` let them read and update `users` and
write `audit_log`; the app login (app_rw) can only call the functions.

audit_log.org_id becomes nullable for one case only: an anonymous sign-in refusal from a
person with no org (CHECK constraint). Those rows store the issuer and a hash of the
subject, never an email, and are not readable through the app.
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

AUDIT_LOG = """
ALTER TABLE audit_log ALTER COLUMN org_id DROP NOT NULL;
ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_actor_type;
ALTER TABLE audit_log ADD CONSTRAINT ck_audit_log_actor_type
    CHECK (actor_type IN ('user', 'system', 'anonymous'));
ALTER TABLE audit_log ADD CONSTRAINT ck_audit_log_org_required
    CHECK (org_id IS NOT NULL OR actor_type = 'anonymous');
CREATE POLICY audit_log_sign_in_insert ON audit_log FOR INSERT TO app_migrator
    WITH CHECK (true);
"""

USERS = """
CREATE POLICY users_sign_in_read ON users FOR SELECT TO app_migrator USING (true);
CREATE POLICY users_sign_in_update ON users FOR UPDATE TO app_migrator
    USING (true) WITH CHECK (true);
"""

FUNCTIONS = """
CREATE FUNCTION auth_user_by_subject(p_issuer text, p_subject text)
RETURNS TABLE (user_id uuid, org_id uuid, role text, status text, employee_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    SELECT id, org_id, role, status, employee_id
    FROM users WHERE idp_issuer = p_issuer AND idp_subject = p_subject
$$;

-- First sign-in: bind an invited user (matched by email, case-insensitive) to the
-- identity provider's issuer + subject and activate them. Outcomes: activated,
-- invite_expired, not_registered (no invite), ambiguous (same email invited twice).
CREATE FUNCTION auth_first_sign_in(
    p_issuer text, p_subject text, p_email text, p_request_id text
)
RETURNS TABLE (outcome text, user_id uuid, org_id uuid, role text, status text,
               employee_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
#variable_conflict use_column
DECLARE
    matches integer;
    u users%ROWTYPE;
BEGIN
    SELECT count(*) INTO matches FROM users
    WHERE lower(email) = lower(p_email) AND status IN ('invited', 'expired')
      AND idp_subject IS NULL;
    IF matches <> 1 THEN
        RETURN QUERY SELECT CASE WHEN matches = 0 THEN 'not_registered' ELSE 'ambiguous' END,
            NULL::uuid, NULL::uuid, NULL::text, NULL::text, NULL::uuid;
        RETURN;
    END IF;

    SELECT * INTO u FROM users
    WHERE lower(email) = lower(p_email) AND status IN ('invited', 'expired')
      AND idp_subject IS NULL
    FOR UPDATE;

    IF u.status = 'expired' OR u.invite_expires_at < now() THEN
        UPDATE users SET status = 'expired', version = version + 1, updated_at = now()
        WHERE id = u.id AND status = 'invited';
        INSERT INTO audit_log (org_id, user_id, actor_type, action, resource, resource_id,
                               detail, request_id)
        VALUES (u.org_id, u.id, 'user', 'auth.sign_in_refused', 'user', u.id::text,
                jsonb_build_object('reason', 'invite_expired'), p_request_id);
        RETURN QUERY SELECT 'invite_expired', u.id, u.org_id, u.role, 'expired'::text,
            u.employee_id;
        RETURN;
    END IF;

    UPDATE users SET idp_issuer = p_issuer, idp_subject = p_subject, status = 'active',
        activated_at = now(), last_login_at = now(), version = version + 1,
        updated_at = now()
    WHERE id = u.id;
    INSERT INTO audit_log (org_id, user_id, actor_type, action, resource, resource_id,
                           detail, request_id)
    VALUES (u.org_id, u.id, 'user', 'user.activated', 'user', u.id::text, '{}', p_request_id);
    RETURN QUERY SELECT 'activated', u.id, u.org_id, u.role, 'active'::text, u.employee_id;
END
$$;

-- Audit a refused sign-in. p_org_id/p_user_id are NULL for a person with no account.
CREATE FUNCTION auth_record_refusal(
    p_org_id uuid, p_user_id uuid, p_issuer text, p_subject_hash text, p_reason text,
    p_request_id text
)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    INSERT INTO audit_log (org_id, user_id, actor_type, action, resource, resource_id,
                           detail, request_id)
    VALUES (p_org_id, p_user_id, CASE WHEN p_org_id IS NULL THEN 'anonymous' ELSE 'user' END,
            'auth.sign_in_refused', 'user', p_user_id::text,
            jsonb_build_object('reason', p_reason, 'issuer', p_issuer,
                               'subject_hash', p_subject_hash),
            p_request_id)
$$;

REVOKE ALL ON FUNCTION auth_user_by_subject(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION auth_first_sign_in(text, text, text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION auth_record_refusal(uuid, uuid, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_user_by_subject(text, text) TO app_rw;
GRANT EXECUTE ON FUNCTION auth_first_sign_in(text, text, text, text) TO app_rw;
GRANT EXECUTE ON FUNCTION auth_record_refusal(uuid, uuid, text, text, text, text) TO app_rw;
"""

DOWN = """
DROP FUNCTION auth_record_refusal(uuid, uuid, text, text, text, text);
DROP FUNCTION auth_first_sign_in(text, text, text, text);
DROP FUNCTION auth_user_by_subject(text, text);
DROP POLICY users_sign_in_update ON users;
DROP POLICY users_sign_in_read ON users;
DROP POLICY audit_log_sign_in_insert ON audit_log;
-- Anonymous rows cannot satisfy the old NOT NULL; downgrade is for development only.
-- FORCE RLS would hide them from the owner too, so lift it for the delete.
ALTER TABLE audit_log NO FORCE ROW LEVEL SECURITY;
DELETE FROM audit_log WHERE org_id IS NULL;
ALTER TABLE audit_log FORCE ROW LEVEL SECURITY;
ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_org_required;
ALTER TABLE audit_log DROP CONSTRAINT ck_audit_log_actor_type;
ALTER TABLE audit_log ADD CONSTRAINT ck_audit_log_actor_type
    CHECK (actor_type IN ('user', 'system'));
ALTER TABLE audit_log ALTER COLUMN org_id SET NOT NULL;
"""


def upgrade() -> None:
    for statement in (AUDIT_LOG, USERS, FUNCTIONS):
        op.execute(statement)


def downgrade() -> None:
    op.execute(DOWN)
