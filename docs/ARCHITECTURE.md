# Architecture

This document describes how the application is built: layers, modules, agents and the main flows. Hosting and deployment are out of scope here (see `DEPLOYMENT.md`). Reasons for key choices are in `ARCHITECTURE_DECISIONS.md`.

## 1. System context

```mermaid
flowchart LR
  HR["HR"] --> UI
  N["Nurse"] --> UI
  CO["Compliance Officer"] --> UI
  AD["Admin"] --> UI
  UI["React web app"] -->|HTTPS, bearer token| API["FastAPI backend"]
  UI -->|OIDC sign-in| IDP["Organization identity provider"]
  API --> DB[("PostgreSQL + pgvector")]
  API --> Q["Job queue (Postgres)"]
  Q --> W["Workers: LangGraph runs, scheduled jobs"]
  W --> DB
  W --> LLM["LLM and embeddings provider"]
  W --> OCR["OCR service"]
  W --> REG["Government registries<br/>Nursys, NPPES, OIG list"]
  API --> FS["Document storage"]
  W --> FS
```

Two processes run the same codebase:
- **API process:** handles HTTP requests, short reads and writes, SSE streams, and chat turns.
- **Worker process:** runs verification and report graphs, policy ingestion, outbox dispatch, and scheduled monitoring jobs.

## 2. Layers

Dependencies point one way only.

| Layer | Contains | May call | Must not |
| --- | --- | --- | --- |
| API (routers) | Request/response schemas, auth dependency, HTTP mapping | Services | Touch the database or adapters directly |
| Agents (graphs, nodes, tools) | LangGraph graphs, node functions, tool wrappers | Services, LLM gateway, guardrails | Query tables directly; decide permissions or verdicts |
| Services | Use cases, transactions, authorization checks, audit events | Domain, repositories, adapters, outbox | Contain HTTP or LangGraph types |
| Domain | Pure rules: verification checks, verdict logic, permission policy, value objects | Nothing outside domain | Do I/O |
| Repositories | SQL access through the scoped session | Database | Contain business rules |
| Adapters | LLM, OCR, registries, storage, PII detection, email, job queue | External systems | Contain business rules |

## 3. Modules

Each feature module owns its router, schemas, service, repository and ORM models. Modules talk to each other only through **service functions**, never through another module's repository or models.

| Module | Responsibility | Key collaborators |
| --- | --- | --- |
| `core` | Settings, DB session with RLS context, unit of work, errors, logging, tracing, job queue and outbox interfaces | Everyone |
| `identity` | Token validation, matching the token to an invited or active user, loading role and status from `users`, building the `Principal` | `authz`, `users` |
| `users` | User administration: invite, assign or change role, link nurse to employee, deactivate, reactivate, resend invite; self-change and last-Admin protection | `identity`, `authz`, `employees`, `audit`, `notifications` |
| `authz` | Central permission policy (role × action × resource) and ownership checks | All services and tools |
| `audit` | Append-only audit events | All services |
| `employees` | Employee records, job roles, required credentials | `verification`, `chat` |
| `documents` | Upload validation, hashing, storage, protected preview | `verification` |
| `verification` | Verification service, rules (domain), verdict logic, verification graph | `documents`, `registries`, `approvals`, `llm` |
| `approvals` | HITL items: create, list, decide, resume graphs | `verification`, `reports`, `chat` |
| `registries` | Nursys, NPPES, OIG adapters with a common interface and a fake | `verification`, `monitoring` |
| `policies` | Policy upload, parsing, chunking, embedding, retrieval with audience filter | `chat`, `reports` |
| `chat` | Planner, router graph, flows, memory, summarization, SSE | Most services |
| `reports` | Findings queries, report graph, sign-off | `policies`, `approvals` |
| `orgdata` | Safe SQL tool: generation, validation, execution on views | `chat`, `reports` |
| `monitoring` | Expiry scans, registry change sync, re-verification triggers | `registries`, `verification`, `notifications` |
| `notifications` | In-app notifications; email with links only | `monitoring`, `approvals` |
| `llm` | Gateway: routing, retries, fallback, circuit breaker, budgets, usage logging | Agents, `policies` |
| `prompts` | Versioned prompt files and registry | `llm` |
| `guardrails` | Input checks, PII detection and masking, output checks, citation validation, disclaimers | `chat`, agents |

## 4. Agents

Three LangGraph graphs share one Postgres checkpointer. Each paused thread records the graph version it started on (see ADR-006).

### 4.1 Verification graph

```mermaid
flowchart TB
  S([start]) --> EXT["extract_fields<br/>OCR + vision LLM"]
  EXT --> SCORE["score_extraction<br/>validators, agreement check"]
  SCORE -->|confident| RULES["apply_rules"]
  SCORE -->|low confidence| REV1{{"review_extraction<br/>pause: HR"}}
  REV1 -->|approve or correct| RULES
  REV1 -->|reject| PERS
  RULES --> GOV["gov_check"]
  RULES --> INT["internal_check"]
  GOV --> DEC{"decide<br/>code only"}
  INT --> DEC
  DEC -->|pass| SUM["summarize<br/>template"]
  DEC -->|fail or needs review| REV2{{"review_failure<br/>pause: Compliance Officer"}}
  REV2 --> SUM
  SUM --> PERS["persist_results"]
  PERS --> E([end])
```

Rules:
- State holds IDs, extracted fields, check results and decisions only.
- `decide` is a pure domain function; its inputs and output are stored for audit.
- Every node is safe to re-run; pause nodes create approvals with an upsert.

### 4.2 Chat router graph

```mermaid
flowchart TB
  S([message]) --> IG["input_guard"]
  IG --> SUM["summarize_if_long"]
  SUM --> PLAN["plan_tasks<br/>LLM planner"]
  PLAN --> POST["post_process<br/>validate, gate by role,<br/>tag read or write"]
  POST --> READS["run read tasks<br/>in parallel"]
  READS --> WQ{"write queue<br/>empty?"}
  WQ -->|no| CONF{{"confirm write<br/>pause: same user"}}
  CONF --> EXEC["execute write<br/>own transaction"]
  EXEC --> WQ
  WQ -->|yes| COMP["compose_answer"]
  COMP --> OG["output_guard"]
  OG --> E([reply])
```

- The planner only understands the message. Code checks permissions, tags read or write from a fixed table, and builds the write queue.
- Each read task runs a small tool-calling agent bound to only the tools its intent needs.
- Writes that depend on each other are confirmed together and committed in one short transaction (ADR-012).

### 4.3 Report graph

`gather_scope` → `compute_findings` (SQL, no LLM) → `retrieve_policies` → `draft_report` (LLM) → `check_citations` (loops back on failure, max 2) → `signoff` (pause: Compliance Officer) → `finalize`.

### 4.4 Tools

| Tool | Used by | Roles | Notes |
| --- | --- | --- | --- |
| `search_policies` | policy Q&A, compliance Q&A, reports | All (audience-filtered) | Returns cited excerpts; empty result means "don't know" |
| `query_org_data` | org Q&A, compliance Q&A, reports | HR, Compliance Officer | Read-only views per role; validated SQL |
| `get_my_credentials` | my credentials | Nurse | Fixed query, own rows only |
| `create_employee` | onboarding | HR | Same service as the REST endpoint |
| `start_verification` | upload flow | HR | Same service as the upload endpoint |
| `ingest_policy` | policy upload | Compliance Officer | Same service as the REST endpoint |
| `registry_lookup` | verification graph | System | Normalized result: found, not found, unavailable |

Every tool receives the `Principal` from server config, checks `authz`, writes an audit event, and has a timeout.

## 5. Key flows

### 5.1 Upload and verify (form or chat)

1. API validates the file and the caller (HR, employee in the same org).
2. One transaction: store metadata, create the verification run, write an outbox entry.
3. Outbox dispatcher enqueues a job after commit.
4. Worker runs the verification graph.
5. On a pause, an approval is created and a `review_required` event is published.
6. The UI review screen loads the approval and the protected document preview.
7. The decision endpoint checks role and status, records the decision, and resumes the graph.
8. Final results, checks and audit events are saved; a `completed` event is published.

### 5.2 Chat turn

1. API builds the thread ID from the token's user ID and the session ID.
2. Chat graph runs in the API process for reads (streamed over SSE); long writes enqueue jobs.
3. Pauses for confirmation return a pending action card; the user's next message or button resumes the thread.

### 5.3 User administration and sign-in

1. An Admin adds a user (email, role, and an employee link for nurses). The user is stored as `invited`; the action is audited.
2. The person signs in through the organization's identity provider.
3. On first sign-in, `identity` matches the token's verified email to the invitation, stores the token's issuer and subject, and marks the user `active`. Later sign-ins match on issuer and subject only.
4. On every request, role and status are loaded from `users`. A deactivated user is refused immediately.
5. Granting the Admin role notifies all other Admins.

### 5.4 Continuous monitoring

1. Scheduled job pulls registry changes and scans for upcoming expiries.
2. Each change or threshold creates at most one notification (idempotency key per credential, event and date).
3. Status changes enqueue a re-verification run.

## 6. Cross-cutting mechanisms

| Mechanism | Where | Summary |
| --- | --- | --- |
| Scoped DB session | `core/db` | Every transaction sets org, role and employee session values for RLS |
| Unit of work | `core/db` | Services own transaction boundaries; repositories never commit |
| Outbox | `core/outbox` | Side effects (jobs, events, emails) written in the same transaction, dispatched after commit |
| Job queue | `core/jobs` | Postgres-backed queue behind an interface; retries with backoff; dead-letter status |
| Events | `core/events` | Run and approval events published to SSE subscribers; Postgres LISTEN/NOTIFY first, swappable. Published inside the change's transaction (`pg_notify` delivers only on commit), so events need no outbox. Event data holds IDs, enums and template text only |
| LLM gateway | `llm` | Single entry point for all model calls (routing, retries, fallback, budgets, usage logs) |
| Prompt registry | `prompts` | Versioned prompt files; version recorded on every call |
| Guardrails | `guardrails` | Input and output checks around every chat turn and model answer |
| Audit | `audit` | One function to record actions; append-only table |
| Config | `core/config` | Typed settings; thresholds configurable |
| Feature flags | `core/flags` | Per role or user; stored in the database |

## 7. External adapters

| Interface | Implementations | Selected by |
| --- | --- | --- |
| `LLMProvider` | Bedrock, Anthropic API, fake | `LLM_PROVIDER` |
| `EmbeddingProvider` | Bedrock, fake | `EMBEDDING_PROVIDER` |
| `OCRProvider` | Textract, local (development only), fake | `OCR_PROVIDER` |
| `RegistryClient` | Nursys, NPPES, OIG, fake | `REGISTRY_*` settings |
| `DocumentStorage` | S3, local filesystem (development only) | `STORAGE_BACKEND` |
| `PIIDetector` | Presidio, regex (tests only) | `PII_DETECTOR` |
| `EmailSender` | SES, console (development) | `EMAIL_BACKEND` |
| `JobQueue` | Postgres queue | `JOB_BACKEND` |

Fakes are first-class: every flow, including human review, must work end to end with fake adapters.

## 8. Frontend structure

| Area | Approach |
| --- | --- |
| Routing | Route groups per role: HR workspace, Nurse "My credentials", Compliance workspace, Admin workspace (users) |
| Data | Generated API client from OpenAPI; server state through TanStack Query |
| Live updates | One SSE hook per run or chat stream, with reconnect and polling fallback |
| Review screens | Shared document viewer with OCR word highlights; editable fields keeping original values |
| Chat | Streaming messages, citation links, pending-action cards for confirmations |
| Access | UI hides what a role can't use, for convenience only; the server enforces everything |
