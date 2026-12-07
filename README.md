# Healthcare Credentials Management System

Verify healthcare staff licenses and documents with an AI pipeline, keep people in the loop where it matters, and give every role a safe, scoped view of compliance.

## What it does

- **HR** onboards employees and uploads licenses and documents, from a form or the chatbot.
- An **AI verification pipeline** extracts the data, checks expiry and role requirements, cross-checks government registries and internal records, and decides pass, fail or needs review.
- **People approve** low-confidence extractions (HR), failed verifications (Compliance Officer) and compliance reports (Compliance Officer).
- **Nurses** see their own credentials and ask policy questions.
- **Compliance Officers** upload policies, ask compliance questions and generate and sign reports.
- A **chatbot** answers policy, compliance and organization questions, limited to what each role may see.
- **Admins** add people to the organization, assign their roles, link nurse accounts to employee records, and deactivate accounts.

## Roles at a glance

| Role | Main actions |
| --- | --- |
| HR | Onboard employees, upload documents, review low-confidence extractions, view verification status, org questions |
| Nurse | View own credentials and status, policy questions |
| Compliance Officer | Upload policies, decide failed verifications, compliance questions, generate and sign reports |
| Admin | Add users, assign and change roles, link nurses to employee records, deactivate accounts. No access to credentials, documents, reports, policies or chat |

## Repository layout

| Path | Contents |
| --- | --- |
| `AGENTS.md`, `CLAUDE.md` | Rules for coding agents |
| `docs/` | Product, architecture and engineering docs (index below) |
| `backend/app/` | FastAPI application, one folder per feature module |
| `backend/app/prompts/` | Versioned prompt files |
| `backend/migrations/` | Alembic database migrations |
| `backend/tests/` | Unit, integration, permission, graph and contract tests |
| `evals/` | LLM evaluation datasets and runner |
| `frontend/src/` | React app, one folder per feature |
| `scripts/` | Seed data and developer utilities |
| `.env.example` | Every environment variable the app reads |

## Prerequisites

- Python 3.13 and [uv](https://docs.astral.sh/uv/)
- Node.js, current LTS release
- Docker (for local PostgreSQL with pgvector and the local identity provider)
- Credentials for an LLM provider, only needed for features that call a model and for `make evals`

## Local setup

1. Copy `.env.example` to `.env` and fill in the values marked `REQUIRED`. Leave real secrets out of version control.
2. Run `make setup` to install backend and frontend dependencies.
3. Run `make dev`. This starts PostgreSQL with pgvector and a local identity provider in Docker, then the API, the worker and the frontend.
4. In another terminal, run `make migrate` and then `make seed` to load the synthetic demo organization and users. If `make migrate` fails at revision `0010` on a database seeded before it (the demo nurse links to an employee that did not exist yet), reset the local database with `docker compose down -v`, then start again from step 3.
5. Open the frontend URL shown by `make dev` and sign in with one of the seeded users (listed in `scripts/seed/README.md`). The seed includes an Admin, who can add further users from the Admin screen.

In a brand-new environment with no users, set `BOOTSTRAP_ADMIN_EMAIL` (and `BOOTSTRAP_ORG_NAME` if no organization exists yet), run `make migrate`, then `make bootstrap-admin` to create the first Admin. It refuses to run if an Admin already exists. The Admin becomes active on their first sign-in with that email.

To work without any model credentials, set `LLM_PROVIDER=fake`. Model-backed steps then return scripted responses, which is enough to exercise every flow and human review screen.

## Running

| Task | Command |
| --- | --- |
| API, worker and frontend | `make dev` |
| All checks before a commit | `make check` |
| Browser end-to-end tests | `make e2e` |
| LLM evals | `make evals` |
| Regenerate the frontend API client | `make gen-client` |

## Documentation index

| Doc | Purpose |
| --- | --- |
| `docs/PRD.md` | Product requirements, user stories, acceptance criteria |
| `docs/ARCHITECTURE.md` | Modules, agents, flows and interactions |
| `docs/ARCHITECTURE_DECISIONS.md` | Why key decisions were made (ADRs) |
| `docs/TECH_STACK.md` | Technologies and pinned versions |
| `docs/TASKS.md` | Roadmap and task progress |
| `docs/API_SPEC.md` | Endpoints, request and response shapes, status codes |
| `docs/DATABASE.md` | Tables, relationships, indexes, RLS, migrations |
| `docs/AUTH.md` | Authentication, roles and permissions |
| `docs/ERROR_HANDLING.md` | Error format, logging, retries, safe defaults |
| `docs/SECURITY.md` | Data protection, threats and controls |
| `docs/TESTING.md` | Test levels, scenarios and evals |
| `docs/DEPLOYMENT.md` | Environments and deployment (to be decided) |
| `docs/CODING_STANDARDS.md` | Naming, structure and code quality rules |
| `docs/IMPLEMENTATION_RULES.md` | Plan, approve, implement, verify workflow |
| `docs/DEBUGGING.md` | How to find root causes before fixing |

## Data handling

This system processes protected health and personal information. Never commit real documents, export real data to local machines, or paste real records into issues, chats or prompts. Development and tests use synthetic data only. See `docs/SECURITY.md`.

## Disclaimer

The system supports credentialing staff; it does not replace their judgement. Policy and compliance answers are informational and are not legal or medical advice.
