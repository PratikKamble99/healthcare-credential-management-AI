# Architecture decisions (ADRs)

Each record explains a decision, why it was made, and what it costs. Coding agents must follow accepted ADRs. To change one, propose a new ADR that supersedes it; never edit an accepted record's decision.

## How to add an ADR

1. Copy the template at the end. Use the next number.
2. Status starts as `Proposed`. It becomes `Accepted` after approval.
3. When superseded, set status to `Superseded by ADR-XXX` and leave the text unchanged.

## Index

| # | Title | Status |
| --- | --- | --- |
| 001 | Feature modules in a layered monolith | Accepted |
| 002 | LangGraph with a Postgres checkpointer for agents | Accepted |
| 003 | PostgreSQL with pgvector as the only datastore | Accepted |
| 004 | Defence in depth: central `authz` policy plus row-level security | Accepted |
| 005 | Principal injected by the server, never by the model | Accepted |
| 006 | Versioned graphs; paused threads resume on their own version | Accepted |
| 007 | Verdicts and permissions are deterministic code | Accepted |
| 008 | Chat uses a planner and router with per-intent tools | Accepted |
| 009 | Org Q&A through a read-only SQL tool on role views | Accepted |
| 010 | Postgres-backed job queue behind an interface | Accepted |
| 011 | Transactional outbox for side effects | Accepted |
| 012 | Write tasks run one at a time; linked writes confirm together | Accepted |
| 013 | Extraction uses OCR and a vision model together | Accepted |
| 014 | All model calls go through one LLM gateway | Accepted |
| 015 | Authentication with the organization's OIDC provider | Partly superseded by ADR-024 (where roles come from) |
| 016 | SQLAlchemy 2 async with psycopg 3 | Accepted |
| 017 | Server-sent events for live updates | Accepted |
| 018 | Prompts as versioned files | Accepted |
| 019 | Template-based verification summaries | Accepted |
| 020 | Synthetic data outside production | Accepted |
| 021 | Presidio for PII detection | Accepted |
| 022 | Generated TypeScript API client | Accepted |
| 023 | Deployment deferred | Accepted |
| 024 | Roles managed in the app by an Admin role | Accepted |
| 025 | SQL-tool schema context from introspected views, not a parallel file | Accepted |
| 026 | Identity and payload integrity for human-confirmed graph actions | Accepted |
| 027 | LangGraph checkpoint runs inside the RLS boundary | Accepted |

---

## ADR-001: Feature modules in a layered monolith

- **Context:** A small team building a regulated system for one organization. Microservices would add network failure modes and deployment work without benefit at this scale.
- **Decision:** One backend codebase, organised by feature module, with layers (API, agents, services, domain, repositories, adapters) and one-way dependencies. Modules interact only through service functions. API and worker are two processes of the same codebase.
- **Alternatives:** Microservices; layer-first folders (`routers/`, `services/`).
- **Consequences:** Simple to run and test. Boundaries must be protected by review and import-lint rules, or they erode.

## ADR-002: LangGraph with a Postgres checkpointer for agents

- **Context:** Verification and reports must pause for people for hours or days and resume exactly where they stopped, surviving restarts.
- **Decision:** Use LangGraph graphs with `interrupt()` for human review and the Postgres checkpointer for durable state.
- **Alternatives:** Custom state machine with status columns; Step Functions or Temporal.
- **Consequences:** Pause/resume is built in and state is inspectable. Nodes must be idempotent because a resumed node re-runs from the top. State shape changes need versioning (ADR-006).

## ADR-003: PostgreSQL with pgvector as the only datastore

- **Context:** Relational data, vectors, job queue, checkpoints and audit all need the same access rules and backups.
- **Decision:** PostgreSQL for everything, with pgvector (HNSW) for policy embeddings.
- **Alternatives:** Separate vector database; Redis for queues.
- **Consequences:** One security model (RLS) and one backup. Vector search must handle filtered queries carefully (iterative scans, pgvector 0.8+).

## ADR-004: Defence in depth: central `authz` policy plus row-level security

- **Context:** Data can be reached through API, tools, retrieval and model-generated SQL. A single missed check would leak PHI.
- **Decision:** A single `authz` policy is checked in routes, services and tools; Postgres RLS (forced) is the final backstop on every table.
- **Alternatives:** Application checks only; RLS only.
- **Consequences:** Two places to update for new tables and actions; tests (permission matrix and RLS suite) keep them in sync.

## ADR-005: Principal injected by the server, never by the model

- **Context:** Prompt injection could make a model pass someone else's ID or claim a different role.
- **Decision:** The principal is built from the token and passed to graphs and tools through server config. Tools never take identity as an argument and re-authorize every resource they load.
- **Consequences:** A fooled model still cannot reach out-of-scope data.

## ADR-006: Versioned graphs; paused threads resume on their own version

- **Context:** Paused runs may outlive a deployment that changes the graph.
- **Decision:** Each graph has a version constant stored with the run. Old versions stay loadable until their paused threads are finished or migrated.
- **Consequences:** Small amount of extra code per graph change; avoids corrupting paused runs.

## ADR-007: Verdicts and permissions are deterministic code

- **Context:** Model output is probabilistic; a wrong "pass" is the worst failure in this system.
- **Decision:** The model extracts fields and writes text only. Rules, verdicts, permission decisions and read/write tagging are pure, unit-tested functions.
- **Consequences:** Predictable, auditable outcomes; some flexibility is traded for safety.

## ADR-008: Chat uses a planner and router with per-intent tools

- **Context:** One agent with all tools is hard to secure and evaluate; users ask several things at once.
- **Decision:** A planner turns a message into up to 3 tasks. Code gates each by role, tags read or write, and routes each to a small flow with only its tools.
- **Consequences:** More components, but each is testable and the tool list is a permission boundary.

## ADR-009: Org Q&A through a read-only SQL tool on role views

- **Context:** HR and compliance need ad-hoc questions answered; fixed queries can't cover them.
- **Decision:** The model writes one SELECT over role-specific views; sqlglot validates it; it runs as `sql_reader` in a read-only transaction with a timeout and row limit; RLS applies through `security_invoker` views.
- **Alternatives:** Fixed query templates only; free SQL on base tables.
- **Consequences:** Flexible with four independent locks. Views must be maintained as the schema changes.

## ADR-010: Postgres-backed job queue behind an interface

- **Context:** Verification, ingestion and monitoring run in the background and must survive restarts.
- **Decision:** Procrastinate (Postgres-backed) behind a `JobQueue` interface.
- **Alternatives:** Celery with Redis; cloud queues.
- **Consequences:** No extra service now. Can switch to a cloud queue later without touching business code.

## ADR-011: Transactional outbox for side effects

- **Context:** Starting a graph, sending a notification or publishing an event must happen only if the related data change committed.
- **Decision:** Side effects are written to an `outbox` table in the same transaction and dispatched after commit.
- **Consequences:** No ghost jobs for rolled-back data; slight delay before side effects run.

## ADR-012: Write tasks run one at a time; linked writes confirm together

- **Context:** Chat messages can contain several write actions. Holding a transaction open during a human pause is unsafe.
- **Decision:** Reads run in parallel. Writes go into a queue and run one at a time, each in its own short transaction after confirmation. Writes that depend on each other are shown together, confirmed once, re-checked, and committed in one short transaction. No transaction ever spans a pause.
- **Consequences:** Clear confirmations and no half-done linked changes; users confirm more often.

## ADR-013: Extraction uses OCR and a vision model together

- **Context:** Layouts vary across states; auditors may need evidence of where each value came from.
- **Decision:** Run OCR (word boxes) and a vision model; compare. Agreement raises confidence; disagreement goes to HR review with both values.
- **Consequences:** Higher cost per document; better accuracy and evidence.

## ADR-014: All model calls go through one LLM gateway

- **Context:** Routing, retries, fallback, budgets and cost logging must be consistent.
- **Decision:** A gateway module is the only way to call models. Routes per task in config; transient-error retries; fallback model; circuit breaker; safe defaults; usage logging without content.
- **Consequences:** One place to change providers; fallback models must pass the same evals.

## ADR-015: Authentication with the organization's OIDC provider

- **Status:** Partly superseded by ADR-024. Authentication through OIDC still applies; roles no longer come from identity-provider groups.
- **Context:** Staff already have accounts and MFA; access must end when they leave.
- **Decision:** OIDC with PKCE; roles from identity-provider groups re-read on every request. Keycloak locally.
- **Consequences:** No passwords stored; depends on the organization's IdP configuration.

## ADR-016: SQLAlchemy 2 async with psycopg 3

- **Context:** Need typed queries, migrations and the same driver as the LangGraph checkpointer.
- **Decision:** SQLAlchemy 2 (async) with psycopg 3; Alembic for migrations.
- **Consequences:** One driver to tune; RLS session values set through the session helper.

## ADR-017: Server-sent events for live updates

- **Context:** The UI needs one-way progress for runs and streamed chat text.
- **Decision:** SSE with Postgres LISTEN/NOTIFY behind an events interface; polling fallback in the UI.
- **Alternatives:** WebSockets.
- **Consequences:** Simpler than WebSockets; works through standard HTTP infrastructure.

## ADR-018: Prompts as versioned files

- **Context:** Prompt changes alter behaviour like code changes do and must be auditable.
- **Decision:** Prompts live in versioned files; every model call records the prompt version; changes require evals.
- **Consequences:** Clear history and replay; slightly more ceremony for small wording changes.

## ADR-019: Template-based verification summaries

- **Context:** A model-written summary could state something not supported by the checks.
- **Decision:** Verification summaries are built from templates using stored check results.
- **Consequences:** Less fluent text; no hallucinated claims in audit records.

## ADR-020: Synthetic data outside production

- **Context:** Real PHI in development, tests or prompts to unapproved services is a breach risk.
- **Decision:** Development, tests, evals and demos use synthetic data generated by factories and templates. Reviewer corrections enter eval sets only after de-identification.
- **Consequences:** Some real-world quirks are learned later; shadow mode compensates.

## ADR-021: Presidio for PII detection

- **Context:** Regex misses names and free-text identifiers.
- **Decision:** Microsoft Presidio behind a `PIIDetector` adapter; regex only in tests.
- **Consequences:** Extra model download and latency; better masking coverage.

## ADR-022: Generated TypeScript API client

- **Context:** Frontend and backend types drift when written by hand.
- **Decision:** Generate types and the client from the backend OpenAPI schema (`make gen-client`).
- **Consequences:** API changes surface as TypeScript errors immediately.

## ADR-023: Deployment deferred

- **Context:** The team wants to finish application design first.
- **Decision:** No hosting or deployment work until a later ADR. Code follows the portability rules in `DEPLOYMENT.md`.
- **Consequences:** Some infrastructure choices (key management, monitoring vendor) remain open and are behind adapters.

## ADR-024: Roles managed in the app by an Admin role

- **Context:** The organization wants a person inside the app to add users and assign roles, without asking IT to change identity-provider groups for every access change.
- **Decision:** The identity provider handles authentication only (optionally also requiring an app-access group). Roles and account status live in the `users` table and are changed only by Admins through the `users` service. People are invited by email; on first sign-in a verified email from the trusted issuer links the token's subject to the invitation, and later sign-ins match on issuer and subject. Role and status are re-read from the database on every request. Admin is a separate role with no access to credential data (separation of duties). Safeguards: no self role change or self-deactivation; the last active Admin is protected; granting Admin notifies other Admins; every change is audited with old and new values; the first Admin is created by a bootstrap command.
- **Alternatives:** Roles from identity-provider groups (original ADR-015): fewer moving parts, but every access change needs IT. Automatic provisioning from the identity provider (SCIM): a possible later addition.
- **Consequences:** Access changes are immediate and visible in the app. Admin accounts become high-value targets and need MFA and close auditing. If a person's email changes at the identity provider, the existing link by subject keeps working; a new person reusing an old email cannot take over an account.

## ADR-025: SQL-tool schema context from introspected views, not a parallel file

- **Status:** Accepted
- **Date:** 2026-11-26
- **Context:** The org Q&A SQL tool (ADR-009) lets the model write a `SELECT` over role-scoped views, so the model must be told the available schema. A hand-maintained schema file (YAML/JSON) would be a second source of truth beside the view DDL in migrations; when the two drift, the model is handed a column that no longer exists (generation breaks) or one that was just added and should not be exposed (PHI leak). This is the "view drift" threat in `SECURITY.md §3`.
- **Decision:** The schema and column meaning given to the model are **derived from the live allow-listed views**: introspect `information_schema`/`pg_catalog` for columns and types, and read `COMMENT ON VIEW/COLUMN` (set in the same migration that creates the view) for semantics. This context is built once at startup and cached. The curated parts that are genuinely prompt content — few-shot question→SQL examples and the safety rules (minimum cell size, which columns may appear in `WHERE`) — live in a versioned prompt file under `backend/app/prompts/` (ADR-018, rule 10). A column-snapshot test (T8.8) asserts the schema handed to the model matches the live views on every PR. No separate `*.yml` schema registry.
- **Alternatives:** Hand-written per-view YAML/JSON cards: richer in one place, but a parallel source that must be sync-tested and is the thing most likely to drift. Typed view models in code (SQLAlchemy/Pydantic): extra machinery to map read-only views for ~4 views. Static schema baked into the prompt: simplest, but manual drift unless diffed against the catalog. Schema registry / RAG-over-schema: overkill for a handful of role-scoped views in one org.
- **Consequences:** One source of truth (the view DDL plus its comments), so the model's schema can never drift from what it may query. Every new or changed view must carry column comments, and the startup introspection adds a small cache to maintain. Reconsider YAML cards only if curated per-view docs (join hints, example questions) become valuable enough to justify the sync test.

## ADR-026: Identity and payload integrity for human-confirmed graph actions

- **Status:** Accepted
- **Date:** 2026-11-26
- **Context:** Graphs pause for human confirmation (chat write confirmations; verification and report reviews) and resume later — minutes to days. Between showing a confirmation card and executing, two things can change: the person's role or status (an Admin may deactivate or re-role them), and, if any parameter were recomputed, *what* gets written. Identity is re-read every request (ADR-024), but a paused graph holds state server-side, and rule 9 keeps only IDs/small results in that state.
- **Decision:** When a confirmed action executes on resume: (1) the `Principal` is re-derived **fresh from the confirming request's token** and `authz` is re-run against the action at execute time — a now-deactivated or re-roled user's confirmation is refused; the confirmation must come from the same user the approval was requested for (`approvals.requested_for_user_id`). (2) The approved action is **immutable between show and execute** — `execute` consumes the exact parameters captured when the card was shown (the "frozen approval payload"); nothing is re-planned or re-resolved from the latest message. (3) The frozen payload's source of truth is the **LangGraph checkpoint** (where the thread's state and messages already live), not a parallel copy. The only things evaluated live at execute are identity and authorization, against the frozen action.
- **Alternatives:** Trust the plan-time authorization (faster, but a deactivated user could still write). Re-derive parameters at execute from the current message (keeps nothing frozen, but what runs can differ from what was approved — a prompt-injection or fast second message could swap the audience or the file). Store the frozen payload in `approvals.payload` as the authority (duplicates the checkpoint and risks the two disagreeing).
- **Consequences:** A confirmation means "do exactly this, if I'm still allowed." Permission changes take effect even on in-flight confirmations. The checkpoint is authoritative for paused actions, which raises the bar on protecting it (ADR-027). The confirmation card's summary and the executed action are provably the same payload, closing the show-vs-execute gap for prompt injection.

## ADR-027: LangGraph checkpoint runs inside the RLS boundary

- **Status:** Accepted
- **Date:** 2026-11-26
- **Context:** Chat messages and paused graph state live in the LangGraph Postgres checkpointer's tables (`DATABASE.md`; ADR-002), and ADR-026 makes the checkpoint authoritative for frozen write payloads. Users type PHI into messages ("onboard Jane Doe, DOB …"), so the checkpoint is the largest store of chat PHI. Non-negotiable rule 2 requires every data access to go through a scoped session with RLS set, on every table — but the checkpointer is a third-party library that owns its schema and runs its own SQL keyed by `thread_id`, with no org scoping of its own.
- **Decision:** Bring the checkpointer inside the RLS boundary instead of relying only on the application `thread_id` ownership check. (1) Run every checkpointer read/write on the **request's scoped transaction**, so its SQL executes with the session's org/role/user values set — the checkpointer shares that connection, never a separate unscoped pool connection. (2) Stamp org with a database **column default** on the checkpoint tables (`org_id uuid NOT NULL DEFAULT current_setting('app.org_id')::uuid`), so the library's plain `INSERT` gets org set without the library knowing. (3) Add **RLS policies** on the checkpoint tables keyed to those session values. (4) Keep the `thread_id`-embeds-user-id check as the application layer (defence in depth, ADR-004).
- **Alternatives:** Leave the checkpoint outside RLS and rely on the `thread_id` check only — breaks rule 2 for the largest PHI store on an explicit "never." Keep PHI out of the checkpoint by storing only references — does not help, because messages already carry PHI into the checkpoint regardless.
- **Consequences:** Rule 2 holds for the checkpoint as for every other table, with the library unmodified. Cost: custom RLS and a defaulted column sit on vendor-owned tables, so a `langgraph-checkpoint-postgres` upgrade can change them — a migration plus a test must re-verify the RLS and default survive each upgrade (`# ponytail: custom RLS on vendor tables — re-verify on every checkpointer upgrade`). Checkpoint retention/purge on session delete is handled separately (open task).

## ADR-028: Field encryption with KMS envelope keys and a re-encrypt command

- **Status:** Accepted
- **Date:** 2026-12-01
- **Context:** `_enc` columns (SECURITY.md §Encryption) were encrypted with a local AES key from the environment, which is refused in production. Production needs keys held in AWS KMS, a way to rotate keys, and a path to move existing values off the local key.
- **Decision:** Envelope encryption (`app/core/crypto.py`). At startup each process gets one data key from KMS (`GenerateDataKey`, AES-256, fixed encryption context) and encrypts values locally with AES-256-GCM, binding each value to its org, row and column. A stored value starts with a format byte: `` local key, `` KMS (followed by the wrapped data key, nonce and ciphertext). Readers unwrap each distinct data key once with KMS `Decrypt` and cache it in the process. New values use the configured backend; older formats stay readable while their key is configured. Rotation: KMS automatic key rotation (old wrapped keys keep working), plus `make reencrypt-fields`, which rewrites every value not in the current format, per org as `system`, so an old key can then be removed. If KMS cannot be reached at startup, the process does not start; a value whose key is not configured fails to decrypt (never an empty value).
- **Alternatives:** KMS `Encrypt`/`Decrypt` per value — simplest, and the plaintext key never leaves KMS, but one network call per field read or write (slow list pages, KMS quotas and cost). A database table of wrapped keys — more moving parts with no benefit over storing the wrapped key in each value.
- **Consequences:** One KMS call per process start and one per distinct data key read. A plaintext data key lives in process memory while the process runs. Each value is about 200 bytes larger (the wrapped key). Every new `_enc` column must be added to `app/reencrypt.py`. The decrypt API is async (it may call KMS).

---

## Template

### ADR-XXX: Title

- **Status:** Proposed
- **Date:** YYYY-MM-DD
- **Context:** What problem or force led to this decision.
- **Decision:** What we will do.
- **Alternatives:** What else was considered and why not.
- **Consequences:** What gets easier, what gets harder, what we must now maintain.
