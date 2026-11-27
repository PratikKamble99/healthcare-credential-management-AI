# Tasks

How to use this file:
- Work milestones in order; tasks within a milestone can run in parallel when their dependencies are done.
- Tick a task only when it meets the Definition of Done in `AGENTS.md`.
- Add new tasks with the next free ID in the same milestone. Reference task IDs in commits, PRs and any `TODO`.
- Status legend: `[ ]` not started, `[~]` in progress (add owner), `[x]` done, `[!]` blocked (add reason).

## Milestone overview

| # | Milestone | Exit criteria |
| --- | --- | --- |
| M0 | Repository and tooling | `make check` runs green on an empty app |
| M1 | Core platform | Permission matrix and RLS tests run; audit and outbox work; Admin can add and manage users |
| M2 | Employees and documents | HR onboards and uploads; nurse sees only own data |
| M3 | LLM gateway and prompts | Routing, retries, fallback and usage logs tested |
| M4 | Verification pipeline | Verification evals pass; false-pass = 0 |
| M5 | Approvals and review UI | Every pause path works end to end |
| M6 | Policies and RAG | RAG eval targets met; no audience leaks |
| M7 | Chat | Planner and permission suites pass |
| M8 | Org Q&A and reports | SQL evals and report sign-off flow pass |
| M9 | Monitoring and notifications | Scheduled jobs idempotent and tested |
| M10 | Hardening for pilot | Security tests, shadow-mode tooling, docs complete |

## M0 — Repository and tooling

- [x] **T0.1** Create monorepo layout (`backend/`, `frontend/`, `evals/`, `scripts/`, `docs/`); pin versions from `TECH_STACK.md` in lockfiles. (TypeScript pinned to 5.9.x instead of 7.0, see `TECH_STACK.md`; `make check` arrives with T0.2.)
- [ ] **T0.2** Makefile with all targets listed in `AGENTS.md`.
- [ ] **T0.3** Ruff, mypy strict, ESLint, Prettier, TypeScript strict configs; pre-commit hooks.
- [ ] **T0.4** Docker Compose for local Postgres (pgvector) and Keycloak with seeded sign-in accounts (one per role, including Admin).
- [ ] **T0.5** CI workflow: lint, typecheck, unit and integration tests on every PR (deps: T0.2, T0.3).
- [ ] **T0.6** `.env.example` complete; settings fail fast on missing required values.
- [ ] **T0.7** Settings fail closed on dev-only adapters in a production profile (reject `PII_DETECTOR=regex`, local storage, `LLM_PROVIDER=fake`, etc. when the environment is production). Security risk: dev adapter in prod silently weakens PHI protection (`SECURITY.md §3`).
- [ ] **T0.8** Upgrade frontend to TypeScript 7.x once `openapi-typescript` and `typescript-eslint` support it (deps: T0.1).
- [ ] **T0.9** Approve and add dependencies deferred from T0.1 when first needed: `typescript-eslint` (T0.3), `jsdom` (Vitest DOM env), `@hookform/resolvers` (RHF + Zod), an OIDC client library, Radix components, Bandit vs Semgrep choice, LangSmith SDK (optional).

## M1 — Core platform

- [ ] **T1.1** `core/config`: typed settings, environment profiles.
- [ ] **T1.2** `core/logging`: structlog JSON, request/trace IDs, PHI masking processor; test that masking applies.
- [ ] **T1.3** `core/errors`: error types, problem-details responses, error code catalogue (per `ERROR_HANDLING.md`).
- [ ] **T1.4** `core/db`: async engine, scoped session setting RLS values per transaction, unit of work.
- [ ] **T1.5** Initial migration: organizations, roles, users, audit_log, outbox, idempotency_keys, feature_flags; DB roles; RLS helpers (deps: T1.4).
- [ ] **T1.6** `identity`: OIDC token validation with JWKS cache, first-sign-in matching of invited users by verified email, issuer + subject binding, role and status loaded from `users` on every request, `Principal`.
- [ ] **T1.7** `authz`: action catalogue, policy function, ownership checks, FastAPI dependency (deps: T1.6).
- [ ] **T1.8** `audit`: record function, append-only enforcement test.
- [ ] **T1.9** `core/outbox` and dispatcher; `core/jobs` with Procrastinate behind `JobQueue` interface.
- [ ] **T1.10** `core/events`: publish/subscribe for run and approval events (Postgres LISTEN/NOTIFY) and SSE endpoint helper.
- [ ] **T1.11** Permission matrix test generator: every route × role × own/other/other-org (deps: T1.7).
- [ ] **T1.12** RLS test suite: per table, per role (deps: T1.5).
- [ ] **T1.13** Frontend shell: OIDC sign-in, role-based route groups, generated API client, error and empty states, account-state pages (not registered, expired invite, deactivated).
- [ ] **T1.14** `users` service and API: invite, list, detail with history, change role, deactivate, reactivate, resend invite; self-change and last-Admin protections; Admin-grant notifications; audit with old and new values (deps: T1.6, T1.7, T1.8).
- [ ] **T1.15** `make bootstrap-admin` command: creates the first Admin only when none exists (deps: T1.14).
- [ ] **T1.16** Frontend: Admin workspace (user list, add user, change role, deactivate and reactivate, history) (deps: T1.13, T1.14).
- [ ] **T1.17** User administration test suite per `TESTING.md` (deps: T1.14).
- [ ] **T1.18** LangGraph checkpoint tables inside the RLS boundary (ADR-027): checkpointer runs on the scoped request transaction; `org_id` stamped via `DEFAULT current_setting('app.org_id')`; RLS policies on the checkpoint tables; `thread_id` embeds the user ID. Test asserts the RLS and default survive a `langgraph-checkpoint-postgres` upgrade (deps: T1.4, T1.5).

## M2 — Employees and documents

- [ ] **T2.1** Migration: employees, required_credentials, documents (+ RLS).
- [ ] **T2.2** Employees service and API: create, list, get, update with optimistic locking; duplicate email handling.
- [ ] **T2.3** Required credentials per job role: admin seed and "missing credentials" computation.
- [ ] **T2.4** `DocumentStorage` adapter (local, S3) and upload service: content-type sniffing, size limit, hash, virus-scan hook point.
- [ ] **T2.5** Protected document preview endpoint with audit event.
- [ ] **T2.6** Frontend: employee list, employee detail with credentials and missing list, onboarding form.
- [ ] **T2.7** Nurse "My credentials" API and screen.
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
- [ ] **T4.13** Frontend: upload form with live status panel and results with every check.

## M5 — Approvals and review UI

- [ ] **T5.1** Migration: approvals (+ RLS).
- [ ] **T5.2** Approvals service: create (upsert), list by role, get detail, decide (first wins), resume graph.
- [ ] **T5.3** Interrupt conventions shared by all graphs (payload, expiry, allowed actions).
- [ ] **T5.4** Frontend: HR extraction review screen (document viewer with OCR highlights, editable fields).
- [ ] **T5.5** Frontend: Compliance review screen (checks, registry result, override with required comment).
- [ ] **T5.6** Frontend: review queues per role.
- [ ] **T5.7** E2E tests for every pause and resume path.
- [ ] **T5.8** Confirmed-action contract shared by all interrupt resumes (ADR-026): re-derive the `Principal` fresh from the confirming request and re-run `authz` at execute; confirmation only by `requested_for_user_id`; execute consumes the immutable frozen payload from the checkpoint (no re-plan). Tests: deactivated/re-roled user's confirmation is refused; executed action equals the shown card.

## M6 — Policies and RAG

- [ ] **T6.1** Migration: policies, policy_chunks with HNSW index (+ RLS).
- [ ] **T6.2** Parsing (PDF, DOCX), heading-aware chunking, metadata (section path).
- [ ] **T6.3** Ingestion job: embed, store, supersede older versions.
- [ ] **T6.4** `search_policies` tool: audience filter, score threshold, cited excerpts.
- [ ] **T6.5** Policy Q&A answer prompt and citation validation in output guard.
- [ ] **T6.6** RAG eval datasets and metrics (recall, precision, MRR, faithfulness, audience leak).
- [ ] **T6.7** Frontend: policy library (upload with audience, list, versions).
- [ ] **T6.8** Changing a policy's audience updates all its `policy_chunks.audience` in the same transaction; retrieval test for "audience changed after ingest" (no leak, no over-restriction). Security risk: stale denormalized audience on chunks (`SECURITY.md §3`).

## M7 — Chat

- [ ] **T7.1** Migration: chat_sessions metadata.
- [ ] **T7.2** Chat API: sessions, SSE turn streaming, thread ID from token user.
- [ ] **T7.3** `guardrails`: Presidio adapter, input checks, output checks, disclaimers.
- [ ] **T7.4** Planner prompt and post-processing (validation, gating, read/write tagging, write grouping).
- [ ] **T7.5** Read flows: policy Q&A, my credentials, compliance Q&A (stub until M8), org Q&A (stub until M8).
- [ ] **T7.6** Write flows: onboarding slot filling, chat upload, policy upload; write queue with confirmations.
- [ ] **T7.7** Memory: summarization at token threshold, cut only at human-message boundaries.
- [ ] **T7.8** Planner and permission eval suites.
- [ ] **T7.9** Frontend: chat panel with streaming, citations, pending-action cards.

## M8 — Org Q&A and reports

- [ ] **T8.1** Migration: role-scoped views with `security_invoker`; `sql_reader` grants.
- [ ] **T8.2** Safe SQL tool: generation prompt, sqlglot validation, read-only execution, masking.
- [ ] **T8.3** SQL eval suites: execution accuracy and safety.
- [ ] **T8.4** Migration: compliance_reports (+ RLS).
- [ ] **T8.5** Report graph: findings, retrieval, draft, citation check, sign-off pause.
- [ ] **T8.6** Frontend: reports list, report detail, sign-off.
- [ ] **T8.7** Dashboard summary API and screens.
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
- [ ] **T9.4** Notification service: in-app list, read state; email adapter sends links only.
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
