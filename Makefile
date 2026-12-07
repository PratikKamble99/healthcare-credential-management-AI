# Repo-wide commands (see AGENTS.md §5). Run from the repo root.
# Recipes use only `cd x && cmd` so they work under sh (Linux/CI) and cmd.exe (Windows).

BE := cd backend &&
FE := cd frontend &&

.PHONY: setup dev migrate seed bootstrap-admin lint typecheck test e2e evals gen-client gen-key reencrypt-fields load-oig check audit

setup:
	$(BE) uv sync --locked
	$(FE) npm ci
	-git config core.hooksPath .githooks

lint:
	$(BE) uv run ruff check .
	$(BE) uv run ruff format --check .
	$(FE) npx eslint .
	$(FE) npx prettier --check .

typecheck:
	$(BE) uv run mypy
	$(FE) npx tsc --noEmit

test:
	$(BE) uv run pytest
	$(FE) npx vitest run --passWithNoTests

e2e:
	$(FE) npx playwright test

check: lint typecheck test

# Known-vulnerability scan of locked dependencies (SECURITY.md §Dependencies).
audit:
	$(BE) uv run pip-audit
	$(FE) npm audit --audit-level=high

# Targets below need code from later tasks; each later task replaces its line with the real command.
dev:
	$(error make dev is not available until the API and worker entry points exist (M1); start services with docker compose up -d)

migrate:
	$(BE) uv run alembic upgrade head

# First Admin in a new environment (AUTH.md §1.5); runs as app_migrator like migrations.
bootstrap-admin:
	$(BE) uv run python -m app.bootstrap

# Synthetic demo data for local development; refuses outside APP_ENV=local|test.
seed:
	$(BE) uv run python -m app.seed

# Rewrite encrypted fields with the current key (after a key/backend change; ADR-028).
reencrypt-fields:
	$(BE) uv run python -m app.reencrypt

# First load of the OIG exclusion list (the worker refreshes it weekly; T4.7).
load-oig:
	$(BE) uv run python -m app.registries.oig

# A new FIELD_ENCRYPTION_LOCAL_KEY (base64 of 32 random bytes). Dev only; print, never commit.
gen-key:
	$(BE) uv run python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"

evals:
	$(error make evals is not available until T4.12 (eval runner and datasets))

# OpenAPI schema from the backend, then typed paths for the frontend client (T1.13).
gen-client:
	$(BE) uv run python -m app.openapi_export ../frontend/src/api/openapi.json
	$(FE) npx openapi-typescript src/api/openapi.json -o src/api/schema.d.ts
