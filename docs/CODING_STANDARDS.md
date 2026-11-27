# Coding standards

Consistency beats personal preference. When existing code and this document disagree, follow this document in new code and open a task to fix the old code; do not mix both styles in one change.

## 1. Repository structure

### Backend feature module

Each feature in `backend/app/<feature>/` uses the same files. Create only the ones the feature needs.

| File | Contains | Must not contain |
| --- | --- | --- |
| `router.py` | FastAPI routes, auth dependency, mapping to service calls | SQL, business rules |
| `schemas.py` | Pydantic request/response models | ORM models |
| `service.py` | Use cases, transactions, `authz` checks, audit events, outbox writes | HTTP types, LangGraph types |
| `domain.py` (or `domain/`) | Pure rules and value objects | Any I/O |
| `repository.py` | Queries through the scoped session | Commits, business rules |
| `models.py` | SQLAlchemy ORM models | Logic |
| `errors.py` | Feature-specific domain errors | HTTP status codes |
| `graph/` | LangGraph state, nodes, wiring (agent features only) | Direct DB access |
| `tools.py` | LangChain tool wrappers that call the service | Business rules |
| `adapters/` | Interfaces and implementations for external systems | Business rules |

Cross-feature calls go through the other feature's `service.py` only.

### Frontend feature

`frontend/src/features/<feature>/` contains `api/` (query hooks using the generated client), `components/`, `routes/`, `hooks/`, and tests next to the files they test. Shared UI lives in `frontend/src/shared/`.

## 2. Python

### Tooling
- Ruff for lint and format (project config is the authority). mypy in strict mode; no `Any` without a comment explaining why.
- Python 3.13 features are allowed.

### Naming
| Thing | Style | Example |
| --- | --- | --- |
| Modules, functions, variables | `snake_case` | `start_verification` |
| Classes, Pydantic models | `PascalCase` | `VerificationRun` |
| Constants | `UPPER_SNAKE_CASE` | `MAX_TASKS_PER_MESSAGE` |
| Graph nodes | verb phrase | `extract_fields`, `review_failure` |
| Domain errors | noun + `Error` | `ApprovalAlreadyDecidedError` |
| Booleans | `is_`, `has_`, `can_` | `is_expired` |

### Rules
- Async all the way for I/O. No blocking calls in async code; wrap unavoidable blocking work in a thread.
- Type every function signature. Return Pydantic models or dataclasses, not loose dicts, across module boundaries.
- Services own transactions through the unit of work. Repositories never commit.
- Functions do one thing. If a function needs a comment to separate sections, split it.
- Keep functions under about 40 lines and modules under about 400 lines; split when they grow.
- No global mutable state. Settings and clients come from dependency injection.
- Thresholds and limits come from settings, never literals in logic.
- Use timezone-aware `datetime` in UTC. Never call `datetime.now()` without a timezone.
- Dates for expiry checks are calculated in the organization's time zone (setting).
- Log through the project logger with event names and IDs, never f-strings containing data.
- Raise domain errors from services; never raise `HTTPException` outside routers.
- Comments explain **why**, not what. Docstrings on public service functions, tools and nodes: purpose, inputs, outputs, errors.

## 3. Database code

- All queries go through the scoped session that sets RLS values.
- No string-built SQL. Use SQLAlchemy expressions or bound parameters. The SQL tool is the only place that executes generated SQL, and only after validation.
- Use `SELECT ... FOR UPDATE` or optimistic locking for read-modify-write.
- New tables follow `DATABASE.md` conventions and include RLS in the same migration.

## 4. LangGraph and LLM code

- State is a typed schema holding IDs and small results. No file bytes, no raw document text, no principal.
- Nodes are small, named as verbs, and safe to re-run. Anything before `interrupt()` must be idempotent.
- Decisions that matter (verdict, permission, read/write tagging) live in pure domain functions called by nodes.
- All model calls go through the LLM gateway with a task name. Never instantiate a model client in a node or tool.
- Prompts are files in `backend/app/prompts/<task>/v<N>.md` with a header (task, version, inputs, output schema). Changing a prompt means a new version file.
- Every LLM output that code depends on is parsed into a Pydantic model.
- Tools: typed input and output, docstring written for the model, principal from config, `authz` check, audit event, timeout.
- Graphs carry a `GRAPH_VERSION` constant; changing state shape or node names bumps it.

## 5. TypeScript and React

- TypeScript strict. No `any`; use `unknown` and narrow.
- Components `PascalCase`, hooks `useSomething`, files match their main export.
- All API calls through the generated client and TanStack Query hooks in the feature's `api/` folder. No direct `fetch`.
- Query keys built by a helper per feature; invalidate precisely after mutations.
- Forms use React Hook Form with Zod schemas.
- Every screen handles loading, empty, error and "no access" states.
- Accessibility: semantic elements, labels on inputs, focus management in dialogs, colour never the only signal.
- Never store tokens in localStorage; use the OIDC library's recommended storage.
- Never render HTML from the model or documents without sanitizing.

## 6. Tests

- Follow `TESTING.md`. Tests sit with their level folder (backend) or next to the file (frontend).
- Arrange, act, assert, with one behaviour per test.
- Use factories for synthetic data; never hand-write realistic personal data.

## 7. Git and pull requests

- Branches: `feature/T4.3-extraction-node`, `fix/T5.2-double-decision`.
- Commits: Conventional Commits with task ID, e.g. `feat(verification): add agreement scoring [T4.3]`.
- One task per PR; keep PRs small enough to review in about 30 minutes.
- PR description: what and why, how it was tested, side effects, screenshots for UI.
- No unrelated formatting or refactors in a feature PR.

## 8. Dependencies

- Ask before adding any dependency. Explain why the standard library or an existing dependency is not enough.
- Pin through the lockfile; record the purpose in `TECH_STACK.md`.
