# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

## Current repository state

This repo is **pre-implementation**: only `docs/`, `AGENTS.md`, `CLAUDE.md`, `README.md` and `.env.example` exist. There is no code, no `Makefile`, and no `frontend/` yet — so the `make` commands in `AGENTS.md` won't run until milestone **M0** in `docs/TASKS.md` is built. The `docs/` are the spec and source of truth; start there, work `docs/TASKS.md` in milestone order (currently at T0.1), and build the Makefile/tooling (T0.2–T0.3) before relying on `make check`.

## Claude Code specifics

- Use plan mode for any change that touches more than one module, and always for changes under `backend/app/authz/`, `backend/app/identity/`, `backend/app/users/`, `backend/app/guardrails/`, `backend/app/verification/rules/`, `backend/app/llm/`, `backend/app/prompts/`, `backend/migrations/` or the SQL tool.
- Before ending a task, run `make check` and report the result.
- When a task needs a library detail you are not sure about for the pinned version in `docs/TECH_STACK.md`, say so and ask rather than guessing.
- Keep `docs/TASKS.md` current: tick tasks you finish and add follow-up tasks you discover.
