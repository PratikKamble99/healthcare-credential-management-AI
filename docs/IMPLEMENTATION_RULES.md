# Implementation rules

How a coding agent (or a person) goes from a task to merged code. The aim is predictable, small, reviewable changes, with approval before anything risky.

## 1. The workflow

| Stage | What to do | Output |
| --- | --- | --- |
| 1. Understand | Read the task in `TASKS.md`, the docs listed in `AGENTS.md` for this area, and the existing code. Explain what the current code does | Short summary of current behaviour |
| 2. Clarify | If the task is ambiguous, ask one short question. If you can infer the intent, state the assumption | Question or stated assumption |
| 3. Plan | Write the plan (template below) | Plan |
| 4. Approve | Wait for approval if the plan hits any approval trigger (section 2) | Approved plan |
| 5. Implement | Smallest clean change that meets the plan, in the existing style | Code + tests |
| 6. Verify | Run `make check`; evals if required; manual check of UI changes | Results |
| 7. Report | Summary (template below) | Report |
| 8. Update docs | Tick the task; update any doc made out of date | Updated docs |

## 2. Approval triggers

Stop after the plan and wait for explicit approval when the change touches any of these:

- Database schema, migrations, RLS policies or DB roles
- `identity`, `users` (user administration), `authz`, or anything that decides who can see or do what
- Guardrails, PII handling, encryption, upload validation
- The SQL tool (views, validator, allowed functions)
- Verification rules, verdict logic or thresholds
- Prompts, model routing, embedding model or eval thresholds
- Public API shapes (`API_SPEC.md`) or event formats
- Adding, removing or upgrading a dependency
- Module boundaries, new modules or anything that needs an ADR
- Deleting code, data or tests
- Anything in `DEPLOYMENT.md` scope

Changes outside these (internal refactor within one module, UI copy, a bug fix with a clear root cause and test, docs) may proceed after writing the plan, unless the task says otherwise.

## 3. Plan template

| Section | Content |
| --- | --- |
| Goal | One or two sentences, linked to the task ID |
| Current behaviour | What the code does now |
| Approach | What will change and why this approach; alternatives considered (briefly) |
| Files | Files to add or change |
| Data and API impact | Schema, API, event or prompt changes |
| Security impact | Effect on permissions, PHI or guardrails |
| Tests | Tests to add or change, including failure and permission-denied cases |
| Risks and edge cases | What could go wrong |
| Out of scope | What will not be done |

## 4. Implementation rules

1. **Smallest clean change.** Solve the task; do not redesign around it.
2. **Keep existing architecture and style** unless the approved plan says otherwise.
3. **Stay in scope.** No unrelated refactors, renames or formatting. Note them as follow-up tasks.
4. **Tests with the code**, in the same change. Include failure and permission-denied paths.
5. **One logical change per commit**; one task per PR.
6. **No placeholders left behind** (`pass`, `TODO`, fake returns) unless the plan says so and a task ID is attached.
7. **Do not invent APIs.** If unsure how a library behaves in the pinned version, check its docs or ask.
8. **Follow the non-negotiable rules** in `AGENTS.md` at all times.

## 5. Stop and ask when

- The task conflicts with a non-negotiable rule or a security control.
- The change grows beyond the approved plan (more files, new module, schema change).
- You find a bug or security issue outside the task.
- Tests fail for reasons unrelated to your change.
- Two docs contradict each other.
- You are about to delete or overwrite something you did not create in this task.

## 6. Report template

| Section | Content |
| --- | --- |
| Summary | What was done, in one or two sentences |
| Changes | Each changed file and why |
| How verified | Commands run and results; evals if run |
| Side effects and edge cases | What else this affects |
| Not done / follow-ups | Remaining work with new task IDs |
| Docs updated | Which docs changed |

## 7. Working with multiple sessions or agents

- Each session starts by reading `AGENTS.md` and the task.
- Only one session works on a task at a time; mark it `[~]` with the owner in `TASKS.md`.
- Hand-off notes go in the PR description, not in code comments.
