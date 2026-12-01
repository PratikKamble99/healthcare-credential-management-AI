# Tasks

How to use this file:
- Work milestones in order; tasks within a milestone can run in parallel when their dependencies are done.
- **Backend first.** M0–M9 are backend work. All frontend tasks are grouped in milestone **MF**, which starts after M9. M10 hardening comes last and covers the whole app. Task IDs keep their original milestone prefix.
- Tick a task only when it meets the Definition of Done in `AGENTS.md`.
- Add new tasks with the next free ID in the same milestone. Reference task IDs in commits, PRs and any `TODO`.
- Status legend: `[ ]` not started, `[~]` in progress (add owner), `[x]` done, `[!]` blocked (add reason).

## Milestone overview

| # | Milestone | Exit criteria |
| --- | --- | --- |
| M0 | Repository and tooling | `make check` runs green on an empty app |
| M1 | Core platform | Permission matrix and RLS tests run; audit and outbox work; Admin can add and manage users |
| M2 | Employees and documents | HR onboards and uploads through the API; nurse sees only own data |
| M3 | LLM gateway and prompts | Routing, retries, fallback and usage logs tested |
| M4 | Verification pipeline | Verification evals pass; false-pass = 0 |
| M5 | Approvals | Every pause and resume path works through the API |
| M6 | Policies and RAG | RAG eval targets met; no audience leaks |
| M7 | Chat | Planner and permission suites pass |
| M8 | Org Q&A and reports | SQL evals and report sign-off flow pass |
| M9 | Monitoring and notifications | Scheduled jobs idempotent and tested |
| MF | Frontend | Every screen built against the real API; E2E for every role and pause path passes |
| M10 | Hardening for pilot | Security tests, shadow-mode tooling, docs complete |

## M0 — Repository and tooling

- [x] **T0.1** Create monorepo layout (`backend/`, `frontend/`, `evals/`, `scripts/`, `docs/`); pin versions from `TECH_STACK.md` in lockfiles. (TypeScript pinned to 5.9.x instead of 7.0, see `TECH_STACK.md`; `make check` arrives with T0.2.)
- [x] **T0.2** Makefile with all targets listed in `AGENTS.md`. (`dev`, `migrate`, `seed`, `bootstrap-admin`, `evals`, `gen-client` stop with a "not available until Tx.y" message; each named task wires its real command. On Windows, install GNU make with `winget install ezwinports.make`.)
- [x] **T0.3** Ruff, mypy strict, ESLint, Prettier, TypeScript strict configs; pre-commit hooks. (Git hook in `.githooks/pre-commit`, enabled by `make setup`; on the first commit run `git add --chmod=+x .githooks/pre-commit`. `make typecheck` (mypy: no files in `tests/`) and `make test` (pytest: no tests collected) stay red until the first backend test lands in T0.6.)
- [x] **T0.4** Docker Compose for local Postgres (pgvector) and Keycloak with seeded sign-in accounts (one per role, including Admin). (`compose.yaml`, `docker/`; login roles `app_migrator`/`app_rw`/`sql_reader` and the `vector` extension are created by the init script, grants and RLS by T1.5. Sign-in accounts `hr`, `nurse`, `compliance`, `admin` @example.com carry no roles in tokens.)
- [x] **T0.5** CI workflow: lint, typecheck, unit and integration tests on every PR (deps: T0.2, T0.3). (GitHub Actions, `.github/workflows/ci.yml`: `make check` plus a `make audit` job running pip-audit and npm audit. Red until T0.6 adds the first backend test.)
- [x] **T0.6** `.env.example` complete; settings fail fast on missing required values. (`backend/app/core/config.py`: `Settings` mirrors `.env.example`, conditional requirements such as `ANTHROPIC_API_KEY` when `LLM_PROVIDER=anthropic`; `load_settings()` raises `SettingsError` naming settings, never values. A test keeps `.env.example` and `Settings` in sync.)
- [x] **T0.7** Settings fail closed on dev-only adapters in a production profile (reject `PII_DETECTOR=regex`, local storage, `LLM_PROVIDER=fake`, etc. when the environment is production). Security risk: dev adapter in prod silently weakens PHI protection (`SECURITY.md §3`). (Full list in `.env.example` under `APP_ENV`; also rejects `LOG_LEVEL=DEBUG` outside local. `APP_ENV` is now required so a missing value cannot fall back to `local`.)
- [ ] **T0.9** Approve and add dependencies deferred from T0.1 when first needed (`typescript-eslint` and `eslint-plugin-react-hooks` added in T0.3; `@eslint/js` declined): `jsdom` (Vitest DOM env), `@hookform/resolvers` (RHF + Zod), an OIDC client library, Radix components, Bandit vs Semgrep choice, LangSmith SDK (optional).
- [ ] **T0.10** Secret scanning in the pre-commit hook and CI (`SECURITY.md` §Secrets); needs a tool choice and approval (e.g. gitleaks).
- [ ] **T0.11** Coverage gate in CI at the `TESTING.md` §3 targets; needs `pytest-cov` (approval) and Vitest coverage provider.
- [ ] **T0.12** When the GitHub repo exists: require the CI checks on `main` via branch protection, enable Dependabot alerts.
- [ ] **T0.13** `make gen-key` (referenced by `.env.example` for `FIELD_ENCRYPTION_LOCAL_KEY`) once the field-encryption key format is decided; validate the key format in `Settings` then.

## M1 — Core platform

- [x] **T1.1** `core/config`: environment profiles and providing `Settings` through dependency injection (typed settings and fail-fast loading done in T0.6). (Profiles are the `APP_ENV` values with the T0.7 rules. `app/main.py` `create_app()` loads settings once at startup into `app.state`; routes use the `get_settings` dependency. Includes `GET /v1/health`. Run with `uvicorn --factory app.main:create_app`.)
- [x] **T1.2** `core/logging`: structlog JSON, request/trace IDs, PHI masking processor; test that masking applies. (Allow-list masking: fields not in `SAFE_KEYS` or ending `_id/_ids/_count/_ms` are masked; kept strings are scanned for email/phone/SSN. Own request log without query strings; uvicorn access log off; httpx/httpcore request logs raised to WARNING because they print full URLs. `org_id`/`user_id`/`role` get bound in T1.6; `trace_id` is null until T1.20.)
- [x] **T1.3** `core/errors`: error types, problem-details responses, error code catalogue (per `ERROR_HANDLING.md`). (`AppError(ErrorCode, detail)` for services; handlers map domain, validation and framework errors to `application/problem+json`; unexpected exceptions become a generic 500, logged once with a masked traceback. Added `malformed_request` (400) and `method_not_allowed` (405) to the catalogue; a test keeps code and doc catalogue in sync.)
- [x] **T1.4** `core/db`: async engine, scoped session setting RLS values per transaction, unit of work. (`Database.unit_of_work(RlsContext)`; values set on every transaction via `after_begin`; no context = no transaction; superuser/`BYPASSRLS` logins refused; integration tests on a testcontainers Postgres. On Windows, async psycopg needs the selector event loop: tests use it; `make dev` must too.)
- [x] **T1.5** Initial migration: organizations, roles, users, audit_log, outbox, idempotency_keys, feature_flags; DB roles; RLS helpers (deps: T1.4). (`backend/migrations/versions/0001_core_platform.py`, plain SQL; RLS forced on every org table; `rls_*()` helpers; grants to `app_rw` (no DELETE except expired idempotency keys; audit_log insert/select only). Added the 4th RLS value `app.user_id`. Login roles stay in the init script. `role_permissions` comes with T1.7. `make migrate` works.)
- [x] **T1.6** `identity`: OIDC token validation with JWKS cache, first-sign-in matching of invited users by verified email, issuer + subject binding, role and status loaded from `users` on every request, `Principal`; bind `org_id`, `user_id`, `role` to the log context (`structlog.contextvars.bind_contextvars`). Sign-in runs before any RLS context exists, so user lookup by issuer+subject, first-sign-in invite matching by email, and auditing `user_not_registered` need narrow `SECURITY DEFINER` functions (new migration) that return only what sign-in needs. (Done: `app/identity/` (`tokens.py` JWKS cache with 60 s refetch cooldown, `service.py`, `router.py` with `get_principal` and `GET /v1/me`); migration `0002` sign-in functions; new setting `OIDC_ALGORITHMS`; anonymous refusals audited with `org_id` NULL; app refuses table-owning logins. Verified with a real Keycloak token. On Windows run uvicorn with `--loop asyncio:SelectorEventLoop`.)
- [x] **T1.7** `authz`: action catalogue, policy function, ownership checks, FastAPI dependency (deps: T1.6). (`app/authz/`: `POLICY` per action and role with scopes org / own employee / own user / org-not-self / audience / required role; pure `decide()`; `authorize()` for services (404 for invisible records, 403 for roles, 422 for Admin self-change); `RequireAction` route dependency. Added `profile.read` for `GET /v1/me`. `role_permissions` table dropped: the code catalogue plus a doc-sync test with AUTH.md is the single source.)
- [x] **T1.8** `audit`: record function, append-only enforcement test. Also audit every authz denial (AUTH.md §5.6): `app/authz/service.py` `denied()` only logs for now. (Done: `app/audit/service.py` `record()` writes in the caller's transaction, detail masked by the shared `mask_fields`, CRITICAL log + re-raise on failure. Denials audited as `authz.denied` in their own transaction; `authorize()` is now async and takes the `Database`. Append-only verified for `app_rw` (UPDATE/DELETE/TRUNCATE refused) and for the owner (UPDATE/DELETE change nothing).)
- [x] **T1.9** `core/outbox` and dispatcher; `core/jobs` with Procrastinate behind `JobQueue` interface. (Done: `outbox.add()` refuses payloads that aren't IDs/counts; the dispatcher queues each row through Procrastinate on the same connection and transaction that marks it dispatched, so each job is queued exactly once; failures count `attempts`, store the error type, and stop with an ERROR log at `JOB_MAX_ATTEMPTS`. Jobs retry with exponential backoff up to `JOB_MAX_ATTEMPTS` runs. Migration `0003`: vendored Procrastinate 3.12.0 schema plus `outbox_pending_orgs()` (SECURITY DEFINER, org IDs only). Worker: `uv run python -m app.worker`.)
- [x] **T1.10** `core/events`: publish/subscribe for run and approval events (Postgres LISTEN/NOTIFY) and SSE endpoint helper. (Done: `EventBus` interface with `PgEventBus`. `publish()` runs `pg_notify` in the caller's transaction, so events go out only on commit; payload limit 7,900 bytes, IDs/enums/template text only. One `LISTEN app_events` connection per process, opened on first subscribe, reconnects with backoff; bounded queue per subscriber (overflow dropped with WARNING). `sse_response()` streams the caller's org + topic with a 15 s ping and ends after a terminal event. `libpq_url()` moved to `core/db`.)
- [x] **T1.11** Permission matrix test generator: every route × role × own/other/other-org (deps: T1.7). (Done: `backend/tests/permissions/test_matrix.py` reads the app's effective route table and each route's `RequireAction`, derives the expected status from `POLICY` scopes (403 role, 404 other-org / not own, 422 Admin self-change, else 2xx) and runs every case against the real app on Postgres, plus 401 without a token. Fails when a route has no action and isn't in `PUBLIC`, is missing from API_SPEC.md, is non-GET without a `REQUEST_BODIES` entry, or names a record without a `RECORDS` fixture. Postgres fixtures moved to the root `tests/conftest.py`. The first route with a path ID (T2.2) must add the first `RECORDS` fixture.)
- [x] **T1.12** RLS test suite: per table, per role (deps: T1.5). (Done: `backend/tests/integration/test_rls.py`, a table of expectations matching DATABASE.md §4: SELECT, INSERT (own org and other org), UPDATE and DELETE for all 5 DB roles on every table, as `app_rw` with raw SQL; plus "no RLS values sees nothing" and "every public table has forced RLS and is in the suite". Found and fixed: the `system` expiry job could not delete idempotency keys (no SELECT policy); migration `0004` lets `system` read and delete only keys older than 24 hours.)
- [x] **T1.14** `users` service and API: invite, list, detail with history, change role, deactivate, reactivate, resend invite; self-change and last-Admin protections; Admin-grant notifications; audit with old and new values (deps: T1.6, T1.7, T1.8). (Done: `app/users/` (router, schemas, service, repository) under `/v1/admin/users`. Last-Admin rule locks the org's active Admins in ID order before the target row (tested with two Admins demoting each other at once). New: `core/idempotency` for ⓘ routes; action `user.update` (display name); error code `wrong_status`; audit allow-list keys `old_role`/`new_role`/`old_status`/`new_status`. Admin grant writes outbox `notifications.admin_granted`; its job only logs per recipient until T9.4. Employee links are checked for uniqueness only until T2.1. Permission matrix now covers the user routes; an allowed case passes on business refusals like 409.)
- [x] **T1.15** `make bootstrap-admin` command: creates the first Admin only when none exists (deps: T1.14). Also creates the organization row: `app_rw` has no INSERT on `organizations`, so decide how (migrator-run command or a definer function). (Done: `app/bootstrap.py`, an operator command run as `app_migrator` with its own settings class. One transaction that locks `users`, refuses if any Admin exists, reuses the only org or creates one from the new `BOOTSTRAP_ORG_NAME`, refuses with several orgs, inserts an invited Admin and a `system` audit row. Migration `0005` adds INSERT/SELECT policies `TO app_migrator`. Tested on a fresh database per test, including first sign-in of the new Admin.)
- [x] **T1.17** User administration test suite per `TESTING.md` (deps: T1.14). (Done: `backend/tests/integration/test_users.py`, whose docstring maps every TESTING.md bullet to its test. Added: invite → first sign-in → active with issuer/subject, same email with a different subject refused; unverified, expired and never-invited first sign-ins refused and audited; PATCH linking a taken employee (409) and making a nurse without one (422); last-Admin for both demote and deactivate when two Admins act at once; one notification per other active Admin (deactivated Admins and non-Admins excluded); the full audit trail of every action with old and new values and no name or reason in it. Non-Admin access is covered by the permission matrix; bootstrap by `test_bootstrap.py`.)
- [x] **T1.18** LangGraph checkpoint tables inside the RLS boundary (ADR-027): checkpointer runs on the scoped request transaction; `org_id` stamped via `DEFAULT current_setting('app.org_id')`; RLS policies on the checkpoint tables; `thread_id` embeds the user ID. Test asserts the RLS and default survive a `langgraph-checkpoint-postgres` upgrade (deps: T1.4, T1.5). (Done: migration `0006` (verbatim library schema, `org_id DEFAULT rls_org_id()` so a missing context fails closed, forced RLS via `rls_checkpoint_visible`); `core/checkpoint.py` (`checkpointer(session)`, `chat_thread_id`, `thread_id`). Tests: a real graph pauses and resumes across two scoped transactions, per-role visibility, refused out-of-scope writes, no-context writes refused, the library's migrations must equal our copy, and its `setup()` leaves RLS and the default intact.)- [x] **T1.19** `make seed`: load synthetic demo data, including one app user per role matching the Keycloak accounts from T0.4 (deps: T0.4, T1.14). (Done: `app/seed.py`, run as `app_migrator` like bootstrap; refuses unless `APP_ENV` is `local` or `test`; fixed IDs make it idempotent. Creates "Demo Hospital (synthetic)" and one invited user per role with the Keycloak emails (invites last 365 days); each becomes active on first sign-in. The nurse links to a fixed employee ID; the seed must create that employee once the table exists (T2.1). Fresh-database test helpers moved to `tests/integration/pg.py` and a `fresh_db` fixture.)
- [x] **T1.20** OpenTelemetry tracing setup: tracer provider, FastAPI request spans, OTLP exporter when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; span attributes follow the same no-PHI rules as logs (deps: T1.2). (Done: `core/tracing.py` builds a per-app TracerProvider (on `app.state`, not global) with the OTLP/HTTP exporter only when the endpoint is set (new dependency `opentelemetry-exporter-otlp-proto-http`). `request_logging` opens one SERVER span per request named by the route template, with method/route/status/request_id only; exceptions are never recorded on spans (error type only). Logs now carry the real `trace_id`. `span_attributes()` masks like logs. Worker/job spans come with the graph tasks.)
- [x] **T1.21** Admin MFA check (AUTH.md §1.4): where the identity provider includes an authentication-method claim (`amr`/`acr`), require MFA for Admin requests; configure Keycloak to emit it (deps: T1.6). (Done: token `amr` parsed (malformed = proves nothing); identity refuses Admin requests without an MFA method with 403 `mfa_required`, audited. New setting `OIDC_ADMIN_MFA` (`required` default, fail closed; `when_claimed` refused in production). Keycloak realm: custom browser flow with AMR references (`pwd`, `otp`), `amr` mapper, dev admin must set up TOTP. Verified live against Keycloak 26.8.2: HR → `["pwd"]`, admin after TOTP → `["otp"]`; the TOTP-setup sign-in itself carries only `pwd`. Test tokens from `FakeIdp` now carry `amr: ["pwd","otp"]` by default.)
- [x] **T1.22** Update `users.last_login_at` on later sign-ins (only first sign-in sets it now), throttled so it is not a write per request (deps: T1.6). (Done: migration `0007` adds the SECURITY DEFINER function `auth_touch_last_login(user_id)`: active users only, writes only when NULL or older than 15 minutes, no `version`/`updated_at` bump. Identity calls it after a request is accepted; refused requests (deactivated, MFA) record nothing.)
- [x] **T1.23** Block `TRUNCATE` on `audit_log` (a `BEFORE TRUNCATE` trigger that raises): RLS does not apply to TRUNCATE, so the table owner (`app_migrator`) can still empty the trail. Schema change, needs approval (deps: T1.8). (Done: migration `0008`, trigger `audit_log_no_truncate` raises `insufficient_privilege` for every role; tested as the owner, rows survive. The owner or a superuser can still drop or disable the trigger with explicit DDL.)
- [x] **T1.24** Housekeeping job: delete finished Procrastinate jobs and dispatched outbox rows after a retention period, so both tables stay small (deps: T1.9). (Done: `app/core/housekeeping.py`, Procrastinate periodic task `core.housekeeping` at minute 17 of every hour, registered by the worker. Deletes succeeded/cancelled/aborted jobs after 7 days (failed jobs kept), sent outbox rows after 7 days (unsent and given-up rows kept), and idempotency keys after 24 hours (the expiry job migration `0004` expected but nobody had built). Outbox and keys are deleted per org in a `system` RLS session. Migration `0009`: `housekeeping_org_ids()` (SECURITY DEFINER, org IDs only), DELETE on `outbox` for `app_rw`, policy `outbox_system_purge` (sent rows only). Retention values are constants until T10.3.)
- [x] **T1.25** Maximum SSE stream lifetime (e.g. a setting, default 10 minutes): an open stream does not re-check the user's role or status, so close it after the limit and let the client reconnect through normal auth (deps: T1.10). (Done: `sse_response(..., max_seconds=MAX_STREAM_SECONDS)` in `core/events`, a constant of 600 s rather than a setting; the stream ends cleanly at the deadline and the browser's EventSource reconnects. Documented in API_SPEC.md §conventions.)
- [x] **T1.26** Checkpoint retention: delete a chat session's threads when the session is deleted and prune old threads on a schedule (`AsyncPostgresSaver.aprune`, run on a scoped `system` session); decide the retention period in DATABASE.md §retention (deps: T1.18, T7.2). (Done, history trim only, as agreed: the hourly housekeeping job runs `aprune(strategy="keep_latest")` on threads idle more than 24 hours, one `system` transaction per thread at REPEATABLE READ (the library requires it). Each thread keeps its latest state, so paused runs and chats still resume; no thread is deleted until the retention period is agreed (T10.3). Deleting a chat's threads on session delete moved to T7.2.)

## M2 — Employees and documents

- [ ] **T2.1** Migration: employees, required_credentials, documents (+ RLS); add the `users.employee_id` foreign key to `employees`. Also make the users service check that a linked employee exists in the same org (today only uniqueness is checked), and add `employees` to the RLS suite. `make seed` links the demo nurse to employee `…de01` (`app/seed.py`): seed that employee too, and make sure the FK migration works on a database seeded before it (or document `docker compose down -v`).
- [ ] **T2.2** Employees service and API: create, list, get, update with optimistic locking; duplicate email handling.
- [ ] **T2.3** Required credentials per job role: admin seed and "missing credentials" computation.
- [ ] **T2.4** `DocumentStorage` adapter (local, S3) and upload service: content-type sniffing, size limit, hash, virus-scan hook point.
- [ ] **T2.5** Protected document preview endpoint with audit event.
- [ ] **T2.7** Nurse "My credentials" API (screen split out to T2.9 in MF).
- [ ] **T2.8** Employee directory for Admins (name, job role, department only) and nurse-to-employee linking in the Admin workspace (deps: T1.14, T2.1).

## M3 — LLM gateway and prompts

- [ ] **T3.1** `prompts` registry: file layout, version IDs, loader, tests.
- [ ] **T3.2** `LLMProvider` adapters: Bedrock, Anthropic API, fake with scripted responses.
- [ ] **T3.3** Gateway: routing config per task, timeouts, retries for transient errors, fallback, circuit breaker.
- [ ] **T3.4** Structured output validation with one repair attempt and safe defaults per task.
- [ ] **T3.5** Usage logging: `llm_calls` table, price table with effective dates, cost computation.
- [ ] **T3.6** Budgets: per turn, per user per day, per org per month; limit responses.
- [ ] **T3.7** `EmbeddingProvider` adapters (Bedrock, fake).

## M4 — Verification pipeline

- [ ] **T4.1** Migration: credentials, verification_runs, verification_checks, field_corrections (+ RLS).
- [ ] **T4.2** `OCRProvider` adapters (Textract, fake).
- [ ] **T4.3** Extraction node: OCR + vision LLM, agreement scoring, per-field confidence.
- [ ] **T4.4** Rules engine (domain, pure): expiry, expiring soon, role relevance, name match; thresholds from config.
- [ ] **T4.5** `RegistryClient` interface, normalized result, fake with all fixture cases.
- [ ] **T4.6** Nursys e-Notify adapter (needs institution API credentials).
- [ ] **T4.7** NPPES adapter; OIG exclusion list loader and lookup.
- [ ] **T4.8** Internal checks: duplicate license on another employee, prior failures.
- [ ] **T4.9** Verdict function (domain, pure) with exhaustive unit tests.
- [ ] **T4.10** Verification graph wiring, versioning, checkpointer, persistence; idempotent nodes.
- [ ] **T4.11** Verification service: start (form and chat), outbox job, run status API, run events.
- [ ] **T4.12** Eval datasets: extraction (synthetic images) and verification scenarios; thresholds file.

## M5 — Approvals

- [ ] **T5.1** Migration: approvals (+ RLS).
- [ ] **T5.2** Approvals service: create (upsert), list by role, get detail, decide (first wins), resume graph.
- [ ] **T5.3** Interrupt conventions shared by all graphs (payload, expiry, allowed actions).
- [ ] **T5.8** Confirmed-action contract shared by all interrupt resumes (ADR-026): re-derive the `Principal` fresh from the confirming request and re-run `authz` at execute; confirmation only by `requested_for_user_id`; execute consumes the immutable frozen payload from the checkpoint (no re-plan). Tests: deactivated/re-roled user's confirmation is refused; executed action equals the shown card.

## M6 — Policies and RAG

- [ ] **T6.1** Migration: policies, policy_chunks with HNSW index (+ RLS).
- [ ] **T6.2** Parsing (PDF, DOCX), heading-aware chunking, metadata (section path).
- [ ] **T6.3** Ingestion job: embed, store, supersede older versions.
- [ ] **T6.4** `search_policies` tool: audience filter, score threshold, cited excerpts.
- [ ] **T6.5** Policy Q&A answer prompt and citation validation in output guard.
- [ ] **T6.6** RAG eval datasets and metrics (recall, precision, MRR, faithfulness, audience leak).
- [ ] **T6.8** Changing a policy's audience updates all its `policy_chunks.audience` in the same transaction; retrieval test for "audience changed after ingest" (no leak, no over-restriction). Security risk: stale denormalized audience on chunks (`SECURITY.md §3`).

## M7 — Chat

- [ ] **T7.1** Migration: chat_sessions metadata.
- [ ] **T7.2** Chat API: sessions, SSE turn streaming, thread ID from token user. Deleting a session also deletes its checkpoint thread (`adelete_thread(chat_thread_id(...))` in the same transaction; from T1.26).
- [ ] **T7.3** `guardrails`: Presidio adapter, input checks, output checks, disclaimers.
- [ ] **T7.4** Planner prompt and post-processing (validation, gating, read/write tagging, write grouping).
- [ ] **T7.5** Read flows: policy Q&A, my credentials, compliance Q&A (stub until M8), org Q&A (stub until M8).
- [ ] **T7.6** Write flows: onboarding slot filling, chat upload, policy upload; write queue with confirmations.
- [ ] **T7.7** Memory: summarization at token threshold, cut only at human-message boundaries.
- [ ] **T7.8** Planner and permission eval suites.

## M8 — Org Q&A and reports

- [ ] **T8.1** Migration: role-scoped views with `security_invoker`; `sql_reader` grants.
- [ ] **T8.2** Safe SQL tool: generation prompt, sqlglot validation, read-only execution, masking.
- [ ] **T8.3** SQL eval suites: execution accuracy and safety.
- [ ] **T8.4** Migration: compliance_reports (+ RLS).
- [ ] **T8.5** Report graph: findings, retrieval, draft, citation check, sign-off pause.
- [ ] **T8.7** Dashboard summary API (screens split out to T8.16 in MF).
- [ ] **T8.8** SQL views use explicit column lists (never `SELECT *`) and exclude free-text/narrative columns; column-snapshot test fails when a view's columns change. Security risk: view drift exposes a newly added sensitive column; free-text that masking can miss (`SECURITY.md §3`).
- [ ] **T8.9** Test asserts every view is created `WITH (security_invoker = true)`. Security risk: one view without it bypasses RLS entirely (`SECURITY.md §2, §3`).
- [ ] **T8.10** Minimum-cell-size suppression on aggregate views (e.g. `v_compliance_summary`); re-identification/inference tests that a narrow query cannot isolate one person. Security risk: small-cell re-identification (`SECURITY.md §3`).
- [ ] **T8.11** SQL validator: function **allow-list** (not deny-list); sqlglot pinned to the Postgres dialect with a round-trip check; differential/fuzz tests against the real DB. Security risk: parser-mismatch filter bypass (`SECURITY.md §3`) (refines T8.2).
- [ ] **T8.12** Redact/parameterize the generated SQL kept for audit so user-supplied values (e.g. a name in a `WHERE`) never land in logs. Security risk: PHI in the audit trail (`SECURITY.md §3`; non-negotiable rule 5).
- [ ] **T8.13** Per-user rate limit plus tight timeout and row limit on `orgdata.query`. Security risk: model-generated expensive queries as a cost/DoS vector (`SECURITY.md §2`).
- [ ] **T8.14** SQL-tool data-exfiltration eval suite: injected instructions that try to widen a `WHERE` or maximize rows within the caller's allowed views (beyond role-escalation). Security risk: authorized-but-wrong exfiltration via prompt injection (`SECURITY.md §4`).
- [ ] **T8.15** Build the SQL-tool schema context by introspecting the allow-listed views (`information_schema`/`pg_catalog`) plus their `COMMENT ON` text, cached at startup; keep example queries and safety rules in the versioned prompt file; no parallel schema file (ADR-025). Column comments added in the view migration (refines T8.1, T8.2).

## M9 — Monitoring and notifications

- [ ] **T9.1** Migration: notifications, credential_monitoring.
- [ ] **T9.2** Expiry scan job (60/30/7 days) with idempotency keys.
- [ ] **T9.3** Registry change sync job; re-verification trigger.
- [ ] **T9.4** Notification service: in-app list, read state; email adapter sends links only. Replace the logging stub in `app/notifications/jobs.py` (`notifications.admin_granted`, from T1.14) with real notifications.

## MF — Frontend (starts after M9)

Grouped by the backend milestone each screen depends on. IDs keep their original prefix.

- [ ] **T0.8** Upgrade frontend to TypeScript 7.x once `openapi-typescript` and `typescript-eslint` support it (deps: T0.1).
- [ ] **T1.13** Frontend shell: OIDC sign-in, role-based route groups, generated API client, error and empty states, account-state pages (not registered, expired invite, deactivated).
- [ ] **T1.16** Frontend: Admin workspace (user list, add user, change role, deactivate and reactivate, history) (deps: T1.13, T1.14).
- [ ] **T2.6** Frontend: employee list, employee detail with credentials and missing list, onboarding form.
- [ ] **T2.9** Frontend: nurse "My credentials" screen (deps: T2.7).
- [ ] **T4.13** Frontend: upload form with live status panel and results with every check.
- [ ] **T5.4** Frontend: HR extraction review screen (document viewer with OCR highlights, editable fields).
- [ ] **T5.5** Frontend: Compliance review screen (checks, registry result, override with required comment).
- [ ] **T5.6** Frontend: review queues per role.
- [ ] **T5.7** E2E tests for every pause and resume path.
- [ ] **T6.7** Frontend: policy library (upload with audience, list, versions).
- [ ] **T7.9** Frontend: chat panel with streaming, citations, pending-action cards.
- [ ] **T8.6** Frontend: reports list, report detail, sign-off.
- [ ] **T8.16** Frontend: dashboard screens (deps: T8.7).
- [ ] **T9.5** Frontend: notification centre.

## M10 — Hardening for pilot

- [ ] **T10.1** Security test pass: prompt injection, role escalation, IDOR, upload abuse (see `SECURITY.md`).
- [ ] **T10.2** Shadow-mode tooling: import manual verification outcomes and compare with system verdicts.
- [ ] **T10.3** Data retention jobs per agreed policy.
- [ ] **T10.4** Accessibility audit (WCAG 2.2 AA) and fixes.
- [ ] **T10.5** Performance check against PRD targets; fix hotspots.
- [ ] **T10.6** Runbooks for review backlogs, registry outages and model outages.

## Blocked on external decisions

| Item | Blocks | Owner |
| --- | --- | --- |
| Nursys e-Notify API credentials | T4.6, T9.3 | Hospital |
| Identity provider choice and optional app-access group | T1.6 in production | Hospital IT |
| Who holds the first Admin account | T1.15 in production | Hospital IT + compliance |
| Retention periods | T10.3 | Compliance |
| Shadow-mode agreement threshold | Pilot start | Compliance + product |
