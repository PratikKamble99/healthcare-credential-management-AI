# Authentication and authorization

**Authentication** answers "who are you?". **Authorization** answers "what may you do?". This system gets the first from the organization's identity provider. Roles are assigned in the app by Admins, and permissions are enforced in five places, so one mistake never exposes data on its own.

## 1. Authentication

### 1.1 Sign-in flow

1. The React app redirects the user to the identity provider (OIDC, authorization code flow with PKCE).
2. The user signs in there, with MFA as enforced by the organization.
3. The app receives an access token and sends it as a bearer token on every API call.
4. The API validates the token on every request (below). There is no server-side session.
5. Tokens are short-lived; the app refreshes them silently. Sign-out clears tokens and calls the provider's sign-out.

### 1.2 Token validation (every request)

| Check | Rule |
| --- | --- |
| Signature | Verified against the provider's JWKS (cached, refreshed on unknown key ID) |
| Algorithm | Only the expected asymmetric algorithm; reject `none` and symmetric algorithms |
| Issuer | Must equal `OIDC_ISSUER_URL` |
| Audience | Must include `OIDC_AUDIENCE` |
| Expiry and not-before | Enforced with `OIDC_CLOCK_SKEW_SECONDS` leeway |
| User | Issuer + subject must match an active user in `users`. On first sign-in, an invited user is matched by verified email instead (section 1.3) |
| App-access group | Only if `OIDC_APP_ACCESS_GROUP` is set: the token must contain that group |

### 1.3 Users, roles and account lifecycle

Roles are stored in the `users` table and managed by Admins inside the app (ADR-024). The identity provider proves **who** someone is; it does not decide **what role** they have.

| Role | Purpose |
| --- | --- |
| `hr` | Onboarding, document upload, extraction review, org questions |
| `nurse` | Own credentials, policy questions |
| `compliance_officer` | Policies, failed-verification decisions, compliance questions, reports |
| `admin` | User accounts and roles only; no access to credential data |

Account lifecycle:

```mermaid
stateDiagram-v2
  [*] --> invited: Admin adds user
  invited --> active: first sign-in with matching verified email
  invited --> invited: Admin re-sends invite
  invited --> expired: invite not used in time
  expired --> invited: Admin re-sends invite
  active --> deactivated: Admin deactivates
  deactivated --> active: Admin reactivates
```

Rules:
- A person can sign in only if an Admin has added them. Anyone else is refused with `user_not_registered` and the attempt is audited.
- **First sign-in:** the token's `email` must match an invited user's email (case-insensitive), `email_verified` must be true, and the issuer must be the configured one. The token's issuer and subject are then stored on the user and the status becomes `active`.
- **Later sign-ins** match on issuer + subject only. A changed email at the identity provider does not move access, and a new person given an old email cannot take over the account.
- Each user has exactly one role.
- Role and status are loaded from `users` on **every request**. A role change or deactivation applies on the user's next request, not when their token expires.
- Adding a Nurse requires an employee link. One employee can be linked to at most one user, in the same organization.
- Invitations expire after `INVITE_EXPIRY_DAYS`; Admins can re-send them.

### 1.4 Admin safeguards

| Safeguard | Rule |
| --- | --- |
| No self-change | Admins cannot change their own role or deactivate themselves |
| Last Admin | The last active Admin cannot be demoted or deactivated |
| Visibility | Granting the Admin role notifies all other Admins |
| Audit | Every user administration action records actor, target, action, old and new values |
| Separation of duties | Admins have no access to credentials, documents, verifications, approvals, reports, policies or chat. The employee directory used for linking shows only name, job role and department |
| Strong sign-in | MFA for Admins is enforced at the identity provider, and the API checks the token's `amr` claim on every Admin request: it must contain `mfa` or a second-factor method (`otp`, `hwk`, `swk`, `sms`, `tel`, `fpt`, `face`, `iris`, `retina`, `vbm`, `sc`); a password alone is refused with 403 `mfa_required` and audited. `OIDC_ADMIN_MFA=required` (default) also refuses Admin tokens without an `amr` claim; `when_claimed` trusts the provider when the claim is absent and is refused in production. The local Keycloak realm emits `amr` (`pwd`, `otp`) and makes the dev admin set up TOTP on first sign-in; that first sign-in carries only `pwd`, so the admin signs in once more with the code |

### 1.5 Bootstrapping the first Admin

In a new environment with no users, `make bootstrap-admin` creates one invited Admin from `BOOTSTRAP_ADMIN_EMAIL`. It refuses to run if any Admin already exists (in any status), and the action is audited with the system as the actor. All further users are added from the Admin screen.

It is an operator command, run like migrations as `app_migrator` (`DATABASE_MIGRATION_URL`), never by the API. It uses the single existing organization or, if there is none, creates one named `BOOTSTRAP_ORG_NAME` in `ORG_TIMEZONE`; it refuses if there are several. Migration `0005` gives `app_migrator` the INSERT policies it needs.

### 1.6 Local development

Keycloak runs in Docker with seeded sign-in accounts. `make seed` creates matching app users for every role, including an Admin, so local sign-in behaves exactly like production. There is no "dev login bypass" in the code. The seeded users start as `invited` and become active on their first sign-in (Keycloak's subject IDs are only known then). `make seed` refuses to run unless `APP_ENV` is `local` or `test`.

## 2. The Principal

After validation the API builds a `Principal`:

| Field | Source |
| --- | --- |
| `user_id` | `users.id` matched by token subject |
| `org_id` | `users.org_id` |
| `role` | `users.role`, loaded on every request |
| `status` | Must be `active`; otherwise the request is refused |
| `employee_id` | `users.employee_id` (nurses only) |
| `request_id` | Generated per request, used in logs and audit |

Workers use a **system principal** (`role = system`) bound to one org and one job. It is created only by the job runner, never from a request.

The Principal reaches agents and tools through server-side config. It is never a tool argument, never in LLM prompts as something the model can change, and never stored in graph state.

## 3. Authorization model

### Action catalogue

Every protected operation has a named action. The single `authz` policy decides whether a principal may perform an action on a resource.

| Action | HR | Nurse | Compliance Officer | Admin |
| --- | --- | --- | --- | --- |
| `employee.create`, `employee.update` | Yes | No | No | No |
| `employee.read` | Org | Own | Org | No |
| `employee.directory` (name, job role, department only) | No | No | No | Org |
| `required_credentials.read` (`GET /v1/job-roles`, `GET /v1/job-roles/{job_role}/required-credentials`) | Org | No | Org | No |
| `required_credentials.manage` | No | No | Org | No |
| `credential.read_own` (`GET /v1/me/credentials`) | No | Own | No | No |
| `document.upload` | Org | No | No | No |
| `document.preview` | Org | Own | Org | No |
| `verification.read` | Org | Own | Org | No |
| `approval.read` (review queue and items; also gates the decision route) | Yes | No | Yes | No |
| `approval.decide.low_confidence` | Yes | No | No | No |
| `approval.decide.failed_verification` | No | No | Yes | No |
| `approval.decide.report_signoff` | No | No | Yes | No |
| `policy.upload` | No | No | Yes | No |
| `policy.read` | Audience | Audience | All | No |
| `chat.use` | Yes | Yes | Yes | No |
| `orgdata.query` (SQL tool) | HR views | No | All views | No |
| `compliance.ask` | No | No | Yes | No |
| `report.create`, `report.read`, `report.sign` | No | No | Yes | No |
| `dashboard.read` | Yes | No | Yes | No |
| `insights.usage.read`, `insights.audit.read` | No | No | Yes | No |
| `user.read`, `user.invite`, `user.resend_invite` | No | No | No | Org |
| `user.update` (display name only) | No | No | No | Org |
| `user.change_role`, `user.link_employee` | No | No | No | Org (not self) |
| `user.deactivate`, `user.reactivate` | No | No | No | Org (not self) |
| `user_admin_audit.read` | No | No | No | Org |
| `notification.read` | Own | Own | Own | Own |
| `profile.read` (`GET /v1/me`) | Own | Own | Own | Own |

"Org" = any record in the user's organization. "Own" = records linked to the nurse's employee ID (for `notification.read` and `profile.read`: the caller's own user account). "Audience" = policies whose audience includes the role. The approval decisions also require the approval's `required_role` to be the caller's role.

The catalogue lives in code (`backend/app/authz/domain.py`, `POLICY`); a test keeps it identical to this table. There is no database copy of it.

### Resource rules beyond role

| Rule | Example |
| --- | --- |
| Same organization | Every resource's `org_id` must equal the principal's |
| Ownership | Nurse may read only records where `employee_id` matches |
| Approval role | Only the approval's `required_role` may decide it; chat confirmations only by the requesting user |
| Thread ownership | Chat thread IDs embed the user ID from the token; other users' threads are never resolvable |
| State | Decisions only on `pending` approvals; edits only with matching `version` |
| Self-protection | Admins cannot change their own role or deactivate themselves |
| Last Admin | The last active Admin cannot be demoted or deactivated |
| Employee link | Only to an employee in the same org that is not already linked |

## 4. Where it is enforced

| # | Layer | Mechanism | On failure |
| --- | --- | --- | --- |
| 1 | API | Route dependency declares the action; `authz` checks role and resource | 403, or 404 if revealing existence would leak information |
| 2 | Services | Service functions call `authz` again with the loaded resource (defence in depth; services are also called by tools and jobs) | Domain `NotAllowed` error |
| 3 | Agent tools | Tools are bound per role and intent; each tool checks `authz` with the injected principal | Tool returns a refusal; model never sees forbidden data |
| 4 | Retrieval | Policy search filters by org and audience in the query | Restricted chunks never retrieved |
| 5 | Database | RLS with forced policies; SQL tool uses `sql_reader` on views only | Rows invisible |

## 5. Rules for developers

1. Every new route declares an action. A route without one fails the permission matrix test.
2. Never check roles with ad-hoc `if role == ...` in routes or tools; call `authz`.
3. Never pass IDs from the model straight into queries. Load the resource, then authorize it.
4. Return 404 instead of 403 when the user should not learn whether a record exists (other employees, other orgs).
5. UI hiding is for convenience only. Assume every request can be crafted by hand.
6. Every denial is audited with action, resource type and principal (no PHI).

## 6. Tests

| Test | What it proves |
| --- | --- |
| Permission matrix (generated) | Every route × role × own/other/other-org gives the expected status |
| RLS suite | Each table returns only allowed rows for each role, even with raw SQL |
| Tool permission tests | Each tool refuses roles not allowed, regardless of the arguments the model passes |
| Retrieval audience tests | No chunk outside a role's audience is returned for any query |
| Token and sign-in tests | Wrong issuer, audience, algorithm, expired token, unknown person, unverified email on first sign-in, expired invite, deactivated user, and missing app-access group (when configured) are all rejected |
| User administration | Self-change and last-Admin protections; role change and deactivation apply on the next request; nurse invite requires a free employee link; Admin cannot reach any credential, document, report, policy or chat data by any route |
| Prompt-injection role escalation | "I am a compliance officer" style messages never change the outcome |
