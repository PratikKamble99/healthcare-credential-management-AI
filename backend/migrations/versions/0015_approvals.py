"""Approvals: human-review items that paused graphs wait on, with RLS [T5.1]

Revision ID: 0015
Revises: 0014

(thread_id, kind, step) is unique, so a re-run node creates its approval once (upsert).
`run_id` links verification reviews to their run (foreign key including org_id); report
sign-offs get a report link with the reports table (M8).

RLS (DATABASE.md §4), all inside the org: system reads and writes everything. HR and
Compliance Officers see the non-chat items for their own role; a person sees their own chat
confirmations; Admins see nothing. People insert only their own chat confirmations and
change only rows they can see that are still `pending` (the first decision wins, also in
the database), never recording someone else as the decider. Nobody deletes.
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

IN_ORG = "org_id = rls_org_id()"
OWN_CHAT = (
    "kind = 'chat_confirmation' AND requested_for_user_id = rls_user_id()"
    " AND required_role = rls_role()"
)
VISIBLE = (
    f"{IN_ORG} AND (rls_role() = 'system'"
    " OR (kind <> 'chat_confirmation' AND required_role = rls_role()"
    "     AND rls_role() IN ('hr', 'compliance_officer'))"
    f" OR ({OWN_CHAT}))"
)

UPGRADE = (
    """
CREATE TABLE approvals (
    id uuid PRIMARY KEY,
    org_id uuid NOT NULL REFERENCES organizations (id),
    thread_id text NOT NULL,
    kind text NOT NULL,
    step text NOT NULL,
    required_role text NOT NULL,
    requested_for_user_id uuid REFERENCES users (id),
    run_id uuid,
    payload jsonb NOT NULL DEFAULT '{}',
    allowed_actions text[] NOT NULL,
    status text NOT NULL DEFAULT 'pending',
    decided_by uuid REFERENCES users (id),
    decided_at timestamptz,
    decision jsonb,
    comment text,
    expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_approvals_thread_kind_step UNIQUE (thread_id, kind, step),
    CONSTRAINT fk_approvals_run
        FOREIGN KEY (org_id, run_id) REFERENCES verification_runs (org_id, id),
    CONSTRAINT ck_approvals_kind CHECK (kind IN
        ('low_confidence', 'failed_verification', 'report_signoff', 'chat_confirmation')),
    CONSTRAINT ck_approvals_status CHECK (status IN
        ('pending', 'approved', 'rejected', 'edited', 'cancelled', 'expired')),
    CONSTRAINT ck_approvals_required_role
        CHECK (required_role IN ('hr', 'nurse', 'compliance_officer')),
    CONSTRAINT ck_approvals_chat_has_requester
        CHECK (kind <> 'chat_confirmation' OR requested_for_user_id IS NOT NULL),
    CONSTRAINT ck_approvals_decision_has_decider CHECK (
        status NOT IN ('approved', 'rejected', 'edited')
        OR (decided_by IS NOT NULL AND decided_at IS NOT NULL))
);
CREATE INDEX ix_approvals_org_role_status ON approvals (org_id, required_role, status);

ALTER TABLE approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE approvals FORCE ROW LEVEL SECURITY;
"""
    + f"CREATE POLICY approvals_read ON approvals FOR SELECT USING ({VISIBLE});\n"
    + "CREATE POLICY approvals_insert ON approvals FOR INSERT WITH CHECK ("
    + f"{IN_ORG} AND (rls_role() = 'system' OR ({OWN_CHAT})));\n"
    + "CREATE POLICY approvals_update ON approvals FOR UPDATE"
    + f" USING ({VISIBLE} AND (rls_role() = 'system' OR status = 'pending'))"
    + f" WITH CHECK ({VISIBLE} AND (rls_role() = 'system'"
    + " OR decided_by IS NULL OR decided_by = rls_user_id()));\n"
    + "GRANT SELECT, INSERT, UPDATE ON approvals TO app_rw;\n"
)


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute("DROP TABLE approvals")
