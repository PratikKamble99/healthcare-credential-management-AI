# AGENTS.md — Rules for coding agents

This file is the entry point for any coding agent (Claude Code, Copilot, Cursor, etc.) working on this repository. Read it fully before every task. It is short on purpose; details live in the linked docs.

## 1. What this project is

A Healthcare Credentials Management System. HR uploads employee licenses and documents. An AI pipeline extracts the data, checks it against rules and government registries, and produces compliance status and reports. A chatbot answers role-scoped questions. Four roles: **HR**, **Nurse**, **Compliance Officer** and **Admin**. Admins manage user accounts and roles and have no access to credential data.

The system handles **real employee PHI/PII**. Security and correctness matter more than speed.

## 2. Read before you touch an area

| If your task touches… | Read first |
| --- | --- |
| Anything (first task in a session) | `docs/IMPLEMENTATION_RULES.md`, `docs/CODING_STANDARDS.md` |
| Product behaviour, user stories | `docs/PRD.md` |
| Module boundaries, flows, agents | `docs/ARCHITECTURE.md`, `docs/ARCHITECTURE_DECISIONS.md` |
| Libraries or versions | `docs/TECH_STACK.md` |
| Endpoints | `docs/API_SPEC.md` |
| Tables, migrations, RLS | `docs/DATABASE.md` |
| Login, roles, permissions, user administration | `docs/AUTH.md` |
| Errors, logging, retries | `docs/ERROR_HANDLING.md` |
| PHI, uploads, LLM safety, SQL tool | `docs/SECURITY.md` |
| Tests and evals | `docs/TESTING.md` |
| A bug or failing test | `docs/DEBUGGING.md` |
| What to build next | `docs/TASKS.md` |

## 3. Non-negotiable rules

These are never broken, even if a task seems to require it. If a task conflicts with one, stop and ask.

1. **Identity comes from the server only.** The `Principal` (user, org, role, employee) is built from the verified token and passed to services and tools through server config. Never accept a role, user ID or org ID from a request body, a tool argument, or LLM output.
2. **Every data access goes through `authz` and a scoped DB session.** No query runs without RLS session values set. Never connect as the table owner or a superuser in application code.
3. **The LLM never decides a verdict or a permission.** Pass/fail, needs-review, and allow/deny are plain, unit-tested code.
4. **Fail closed.** Unknown errors, missing data, failed model calls and registry outages end in "needs human review" or "not allowed". Never "pass" or "allowed".
5. **No PHI in logs, traces, error messages, test fixtures or commits.** Use the logging helpers (they mask). Tests use synthetic data only.
6. **The SQL tool is read-only and view-only.** Never widen its allowed views, roles or functions without an approved ADR.
7. **No secrets in code or docs.** Settings come from environment variables defined in `.env.example`.
8. **Writes are idempotent.** Commands that create or change data use idempotency keys or unique constraints. Side effects after a write go through the outbox.
9. **Graph state holds IDs and small results only.** Never put file bytes or raw document text in LangGraph state.
10. **Prompts live in `backend/app/prompts/` as versioned files.** No inline prompt strings in nodes or tools.
11. **Roles change only through user administration.** Roles and account status live in the `users` table, are re-read on every request, and are changed only by an Admin through the `users` service. No other code path may set a role. Admins never get access to credential, document, verification, report, policy or chat data.

## 4. How to work

Follow `docs/IMPLEMENTATION_RULES.md`. In short:

1. **Understand.** Read the relevant docs and existing code. Explain what the current code does before changing it.
2. **Plan.** Write a short plan: goal, files to change, approach, risks, tests.
3. **Get approval** before coding when the plan touches: database schema, auth/authz, the SQL tool, guardrails, verification rules, prompts or model routing, dependencies, public API shapes, or architecture.
4. **Implement the smallest clean change** that solves the problem, in the existing style.
5. **Verify.** Run lint, type checks and the relevant tests. Run evals when prompts, models, retrieval or rules change.
6. **Report.** What changed, why, how it was verified, side effects and edge cases, and anything left undone.
7. **Update** `docs/TASKS.md` and any doc your change makes out of date.

## 5. Commands

All commands run from the repo root through `make` (the Makefile is created in task T0.2).

| Command | What it does |
| --- | --- |
| `make setup` | Install backend and frontend dependencies |
| `make dev` | Start local Postgres and run API, worker and frontend |
| `make migrate` | Apply database migrations |
| `make seed` | Load synthetic demo data, including one user per role |
| `make bootstrap-admin` | Create the first Admin in a new environment (uses `BOOTSTRAP_ADMIN_EMAIL`) |
| `make lint` | Ruff, ESLint, Prettier check |
| `make typecheck` | mypy (strict) and TypeScript |
| `make test` | Unit, integration, permission and graph tests |
| `make e2e` | Browser end-to-end tests |
| `make evals` | LLM evaluation suites (needs model credentials) |
| `make gen-client` | Regenerate the frontend API client from OpenAPI |
| `make check` | lint + typecheck + test (run before saying a task is done) |
| `make audit` | Known-vulnerability scan of locked dependencies (pip-audit, npm audit) |

## 6. Definition of done

A task is done only when all of these are true:

- `make check` passes.
- New behaviour has tests, including the failure and permission-denied paths.
- New endpoints are in `docs/API_SPEC.md` and covered by the permission matrix test.
- Schema changes have a migration and are reflected in `docs/DATABASE.md`.
- Prompt, model or rule changes have passing evals.
- No new warnings, no skipped or deleted tests, no `TODO` without a task ID.
- `docs/TASKS.md` is updated.

## 7. Never do this

- Never change architecture, add a dependency, or change a library version without approval and, for architecture, an ADR.
- Never edit a migration that has been merged. Write a new one.
- Never disable, skip or weaken a test to make it pass.
- Never catch an exception just to hide it.
- Never make broad refactors or reformat unrelated files inside a feature task.
- Never invent library APIs. If unsure how a library works in the pinned version, check its documentation or ask.
- Never guess at a bug's cause. Follow `docs/DEBUGGING.md`.

## 8. How to communicate

- Use simple, direct English. Explain technical terms in plain words the first time.
- When proposing a fix: what is wrong, why it happens, what must change, then the change.
- Show only the changed parts of code and say why each change was made.
- Point out side effects and edge cases.
- If there are several valid approaches, recommend one and say briefly why.
- Separate facts from assumptions. If you are unsure, say so.
- If the request is unclear, ask one short question. If you can reasonably infer the intent, state your assumption and continue.
