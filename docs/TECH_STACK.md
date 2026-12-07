# Tech stack

Versions below were the latest stable releases on the package registries on **2026-11-26**. At project start (task T0.1), pin exact versions in `backend/uv.lock` and `frontend/package-lock.json`. Those lockfiles are the source of truth; this table records intent.

## Rules

- No new dependency without approval (see `IMPLEMENTATION_RULES.md`). Prefer the standard library or an existing dependency.
- Upgrades happen in their own pull request, never inside a feature task.
- Any upgrade of LangGraph, LangChain, model SDKs, pgvector, sqlglot or Presidio must pass the full eval suite before merging.
- Agents must not rely on remembered APIs for these libraries; check the docs for the pinned version.

## Backend

| Purpose | Choice | Version | Why |
| --- | --- | --- | --- |
| Language | Python | 3.13 | Supported by every library below (Presidio supports below 3.15) |
| Package manager | uv | latest | Fast, reproducible lockfile |
| Web framework | FastAPI | 0.165.x | Async, OpenAPI out of the box, dependency injection for auth |
| ASGI server | Uvicorn | 0.54.x | Standard FastAPI server |
| Validation | Pydantic | 2.14.x | Typed schemas for API, tools, LLM output and state |
| Settings | pydantic-settings | 2.16.x | Typed environment config validated at startup |
| ORM and SQL | SQLAlchemy (async) | 2.1.x | Mature, typed, works with RLS session settings |
| Migrations | Alembic | 1.20.x | Standard with SQLAlchemy |
| Postgres driver | psycopg | 3.3.x | One driver for SQLAlchemy and the LangGraph checkpointer |
| Vector support | pgvector (Python) | 0.5.x | SQLAlchemy vector type and operators |
| Agent orchestration | LangGraph | 1.2.x | Graphs, interrupts, checkpoints, parallel branches |
| Checkpointer | langgraph-checkpoint-postgres | 3.2.x | Durable state for paused runs and chat memory |
| LLM abstractions | langchain-core | 1.8.x | Messages, tools, structured output |
| Bedrock models | langchain-aws | 1.10.x | Bedrock chat and embedding models |
| Anthropic API models | langchain-anthropic | 1.7.x | Direct API for development with synthetic data |
| AWS SDK | boto3 | 1.44.x | Textract, S3, SES adapters |
| SQL parsing | sqlglot | 30.x | Validates the SQL tool's queries |
| PII detection | presidio-analyzer, presidio-anonymizer | 2.2.x | Names, addresses and identifiers beyond regex |
| Job queue | Procrastinate | 3.12.x | Postgres-backed async jobs; no extra service |
| SSE | sse-starlette | 3.7.x | Server-sent events for run and chat streams |
| HTTP client | httpx | 0.28.x | Registry adapters; async, timeouts |
| Retries | tenacity | 9.2.x | Backoff for adapters (LLM gateway has its own policy) |
| JWT and JWKS | PyJWT | 2.15.x | OIDC token validation |
| Multipart uploads | python-multipart | 0.0.x | FastAPI form parsing for document uploads |
| Field encryption | cryptography | 50.0.x | AES-256-GCM for `_enc` columns (`app/core/crypto.py`); already installed with PyJWT's crypto extra |
| Logging | structlog | 26.1.x | Structured JSON logs with masking processors |
| Tracing | OpenTelemetry SDK | 1.45.x | Spans for requests, nodes, tools and model calls |
| Trace export | opentelemetry-exporter-otlp-proto-http | 1.45.x | OTLP over HTTP, only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; request spans come from our own middleware (no auto-instrumentation) |
| LLM tracing (optional) | LangSmith SDK | 0.16.x | Only with a BAA or self-hosting; off by default |

## Backend quality tools

| Purpose | Choice | Version |
| --- | --- | --- |
| Lint and format | Ruff | 0.17.x |
| Type checking | mypy (strict) | 2.4.x |
| Tests | pytest | 9.2.x |
| Async tests | pytest-asyncio | 1.5.x |
| Real Postgres in tests | testcontainers | 4.15.x |
| Dependency audit | pip-audit | latest |
| Static security scan | Bandit or Semgrep | latest |

## Data

| Purpose | Choice | Version | Notes |
| --- | --- | --- | --- |
| Database | PostgreSQL | 17 (minimum 15) | `security_invoker` views need 15+ |
| Vector extension | pgvector | 0.8 or later | Iterative index scans for filtered vector search |
| Vector index | HNSW, cosine distance | — | Embedding size set by `EMBEDDING_DIM` |

## AI services

| Purpose | Choice | Notes |
| --- | --- | --- |
| Chat and vision models | Claude models on Amazon Bedrock (production); Anthropic API or fake (development) | Model IDs live in the routing config, never in code |
| Embeddings | Bedrock embedding model | Changing the model requires re-embedding all policy chunks |
| OCR | Amazon Textract | Word-level boxes for evidence and highlighting |

## Frontend

| Purpose | Choice | Version |
| --- | --- | --- |
| Language | TypeScript | 5.9.x (see note) |
| UI library | React | 19.3.x |
| Build tool | Vite | 8.3.x (+ `@vitejs/plugin-react` 6.3.x, `@tailwindcss/vite` 4.3.x) |
| Routing | React Router | 8.5.x |
| Server state | TanStack Query | 5.108.x |
| Forms | React Hook Form + Zod | 7.92.x / 4.6.x |
| API client | openapi-typescript + openapi-fetch | 7.13.x / 0.17.x |
| OIDC sign-in (code flow + PKCE, tokens in memory) | oidc-client-ts | 3.5.x |
| Styling | Tailwind CSS | 4.3.x |
| Accessible primitives | Radix UI | latest per component |
| Document viewer | pdf.js (pdfjs-dist) | 6.5.x |

**TypeScript note (2026-11-27, T0.1):** TypeScript 7.0 was the original choice, but `openapi-typescript` 7.13 requires TypeScript `^5` and `typescript-eslint` requires `<6.1`. 5.9.x is the only line both support, so it is pinned instead. Move to 7.x once both tools support it (task T0.8).

## Frontend quality tools

| Purpose | Choice | Version |
| --- | --- | --- |
| Unit and component tests | Vitest + Testing Library (`@testing-library/react` + `/dom`) + jsdom | 5.1.x / 16.3.x + 10.4.x / 31.0.x |
| API mocking | MSW | 3.0.x |
| End-to-end tests | Playwright | 1.65.x |
| Lint | ESLint | 10.x |
| TypeScript lint rules | typescript-eslint | 8.74.x |
| React hook lint rules | eslint-plugin-react-hooks | 7.1.x |
| Format | Prettier | 3.10.x |

## Local development services

| Service | Purpose |
| --- | --- |
| PostgreSQL with pgvector (Docker, `pgvector/pgvector:0.8.7-pg17-trixie`) | Database, job queue, checkpoints |
| Keycloak (Docker, `quay.io/keycloak/keycloak:26.8.2`) | Local OIDC identity provider with seeded users per role |
| ClamAV (Docker, `clamav/clamav:1.4.3`, optional profile `clamav`) | Malware scan of uploads (`MALWARE_SCANNER=clamav`); the API talks to clamd over TCP with the standard library. Production runs the same clamd as a separate service |
| Local file storage | Document storage in development |

## Things deliberately not used

| Not used | Reason |
| --- | --- |
| Separate vector database | pgvector keeps vectors under the same RLS and backups |
| Redis (for now) | Postgres covers queue, events and locks for one organization; can be added behind interfaces |
| WebSockets | SSE is enough for one-way progress and chat streaming |
| A single ReAct agent with all tools | Router plus per-intent tools is easier to secure and evaluate |
