"""Record later sign-ins in users.last_login_at [T1.22]

Revision ID: 0007
Revises: 0006

Identity runs before any RLS context, so, like the 0002 sign-in functions, this is a
SECURITY DEFINER function owned by app_migrator (it writes through the existing
`users_sign_in_update` policy). It writes at most once per 15 minutes per user, and does
not bump `version` or `updated_at`, so an Admin editing the user never sees a false
version conflict. Only active users are touched.
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

UP = """
CREATE FUNCTION auth_touch_last_login(p_user_id uuid)
RETURNS void
LANGUAGE sql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
    UPDATE users SET last_login_at = now()
    WHERE id = p_user_id AND status = 'active'
      AND (last_login_at IS NULL OR last_login_at < now() - interval '15 minutes')
$$;
REVOKE ALL ON FUNCTION auth_touch_last_login(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth_touch_last_login(uuid) TO app_rw;
"""

DOWN = "DROP FUNCTION auth_touch_last_login(uuid);"


def upgrade() -> None:
    op.execute(UP)


def downgrade() -> None:
    op.execute(DOWN)
