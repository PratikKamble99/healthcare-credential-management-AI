# Deployment

**Status: to be decided.** Hosting, environments and release process will be designed later. Until then, this file covers only local development and the rules code must follow so it can be deployed anywhere later. Coding agents must not add cloud infrastructure, deployment scripts or CI deploy steps without an approved task.

## 1. Local development (current)

| Component | How it runs locally |
| --- | --- |
| PostgreSQL + pgvector | Docker Compose |
| Keycloak (OIDC) | Docker Compose, seeded realm and users |
| API | `uvicorn` with reload, via `make dev` |
| Worker | Job runner process, via `make dev` |
| Frontend | Vite dev server, via `make dev` |
| Documents | Local folder (`STORAGE_LOCAL_PATH`) |
| Models, OCR, registries | Fakes by default; real providers only with synthetic data |

## 2. Rules code must follow now (so deployment is easy later)

1. **Configuration only through environment variables** listed in `.env.example`. No environment-specific code paths except through settings.
2. **Stateless API processes.** No local files or in-memory state that must survive a restart; use the database, storage adapter or job queue.
3. **Separate processes for API and worker** from the same codebase, selected by command.
4. **Health endpoints:** `/v1/health` (process alive) and an internal readiness check (database reachable, migrations at head).
5. **Migrations run as a separate step**, never automatically at app startup.
6. **Graceful shutdown:** API finishes in-flight requests; workers finish or release the current job.
7. **Logs to standard output** in JSON. No log files.
8. **All external services behind adapters**, so hosting choices change config, not code.

## 3. Decisions pending

| Decision | Notes so far |
| --- | --- |
| Cloud and hosting model | AWS discussed as the likely target |
| Environments | Likely dev, staging (synthetic data only) and production |
| Container build | Not yet defined |
| CI/CD and release strategy | Not yet defined |
| Secrets and key management | Must support field-level encryption keys |
| Backups, recovery targets | To be agreed with the organization |
| Monitoring and alerting stack | Must keep PHI out of third-party tools without a BAA |

When these are decided, this file will be rewritten and an ADR added to `ARCHITECTURE_DECISIONS.md`.
