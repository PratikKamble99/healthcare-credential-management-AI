# Repo-wide commands (see AGENTS.md §5). Run from the repo root.
# Recipes use only `cd x && cmd` so they work under sh (Linux/CI) and cmd.exe (Windows).

BE := cd backend &&
FE := cd frontend &&

.PHONY: setup dev migrate seed bootstrap-admin lint typecheck test e2e evals gen-client check audit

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

evals:
	$(error make evals is not available until T4.12 (eval runner and datasets))

gen-client:
	$(error make gen-client is not available until T1.13 (backend OpenAPI export and frontend client))
