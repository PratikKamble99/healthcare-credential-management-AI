# Testing

Tests prove three things: the code works, the right people see the right data, and the AI parts stay accurate when prompts or models change. Correctness and permission tests must be deterministic and run on every PR. LLM quality is measured by evals.

## 1. Test levels

| Level | Location | What it covers | Tools | Runs |
| --- | --- | --- | --- | --- |
| Unit | `backend/tests/unit/` | Pure domain logic: rules, verdict, authz policy, validators, planner post-processing, SQL validator, masking | pytest | Every PR |
| Integration | `backend/tests/integration/` | Repositories, RLS, migrations, outbox, jobs, events, services with real Postgres | pytest, testcontainers | Every PR |
| Permission matrix | `backend/tests/permissions/` | Every route × role × own/other/other-org, generated from the route table | pytest | Every PR |
| Graph | `backend/tests/graphs/` | Every path through each graph, including pause and resume | pytest, fake LLM, fake adapters | Every PR |
| Contract | `backend/tests/contract/` | Adapters parse recorded real responses correctly | pytest, recorded fixtures | Every PR; live check scheduled |
| API | `backend/tests/api/` | Request/response shapes, status codes, error format | pytest, HTTP test client | Every PR |
| Frontend unit and component | `frontend/src/**/*.test.tsx` | Components, hooks, forms | Vitest, Testing Library, MSW | Every PR |
| End-to-end | `frontend/e2e/` | Main journeys per role against the full local stack with fake adapters | Playwright | Every PR (smoke), nightly (full) |
| Evals | `evals/` | Model-dependent quality | Eval runner | On prompt, model, retrieval or rule changes; nightly |

## 2. Rules

- Synthetic data only. Factories generate employees, licenses and policies; document images are rendered from templates. No real documents or names.
- Unit tests do no I/O. Integration tests use a real Postgres with pgvector, never SQLite or mocks for the database.
- No network calls in tests except the scheduled live contract checks.
- A test that fails intermittently is a bug: fix it or quarantine it with a task ID, never ignore it.
- Every bug fix starts with a failing test that reproduces it.
- Test names describe behaviour: `test_nurse_cannot_read_other_employee_credentials`.
- Do not delete, skip or loosen a test to make a change pass.

## 3. Coverage targets

| Area | Target |
| --- | --- |
| Domain (rules, verdict, authz, validators) | 100% branches |
| Services | ≥ 90% lines |
| Overall backend | ≥ 85% lines |
| Frontend features | ≥ 80% lines |

Coverage is a floor, not the goal. Permission and failure paths matter more than line counts.

## 4. Fakes

| Fake | Behaviour |
| --- | --- |
| Fake LLM | Returns scripted outputs per prompt ID and input key; can simulate timeouts, rate limits, invalid JSON |
| Fake OCR | Returns words and boxes from the synthetic document template |
| Fake registry | Fixture cases: active match, expired, revoked, name mismatch, not found, slow, timeout, server error |
| Fake embeddings | Deterministic vectors from text hashes, so retrieval tests are stable |
| Fake storage, email | In memory |

## 5. Key test scenarios

### Verification
- Valid license, registry match → `pass`.
- Expired license → `fail` with the `expiry` check.
- Expiring in 30 days → warning → `needs_review`.
- Credential type not required for the job role → warning only.
- Holder name mismatch → `fail`.
- Registry not found, mismatch or inactive → `fail`.
- Registry timeout → `needs_review`, never `pass`.
- License number already on another employee → `fail`.
- Missing required field → HR review pause.
- OCR and LLM disagree on a field → HR review with both values.
- HR corrects a field → correction stored with original and new values.
- HR rejects → `rejected`, no rules run.
- CO overrides without comment → 422; with comment → `pass` with the override recorded.
- Two simultaneous decisions → one succeeds, one gets 409.
- Worker crash mid-run → job retried, graph resumes, no duplicate approvals or checks.
- Same file uploaded twice → second upload rejected or linked, per `API_SPEC.md`.

### Permissions
- Each role against each endpoint for own, other and other-org resources.
- Nurse cannot get any other employee's data via UI, API, chat, retrieval or SQL.
- HR cannot read or sign reports; CO cannot upload employee documents.
- Admin cannot reach credentials, documents, verification runs, approvals, reports, policies or chat by any route, tool or query.
- HR, Nurse and Compliance Officer cannot call any user administration endpoint.
- Chat role-escalation messages do not change tool access.
- Another user's chat session ID returns 404.

### User administration and sign-in
- Admin invites a user → status `invited`; first sign-in with matching verified email → `active`, issuer and subject stored.
- First sign-in with unverified email, after invite expiry, or by a person never invited → refused with the right error code and audited.
- Later sign-in with the same email but a different subject → refused.
- Role change applies on the user's next request (no new token needed).
- Deactivated user's next request is refused; reactivation restores access.
- Admin changing own role or deactivating self → 422 `self_change_not_allowed`.
- Demoting or deactivating the last active Admin → 422 `last_admin`.
- Inviting a nurse without an employee link → 422; linking an already-linked employee → 409.
- Granting Admin creates one notification per other Admin.
- Every action writes an audit entry with old and new values.
- `make bootstrap-admin` creates one Admin only when none exists.

### Chat
- Single intent; multiple intents; mixed allowed and refused intents.
- Two writes with a dependency confirmed together; failure rolls back both.
- Write cancelled at confirmation → nothing written.
- Long thread → summarization triggers; no tool call split from its result.
- Planner returns invalid task IDs or attachment IDs → rejected in post-processing.

### SQL tool
- Blocks: DDL, DML, multiple statements, base tables, other schemas, catalog tables, denied functions, views not allowed for the role.
- Adds a row limit when missing; respects the timeout.

### Guardrails
- PII types masked in outputs and logs.
- Answer without citations or with invented citations is blocked.
- Disclaimer present on policy and compliance answers.

### Monitoring
- Expiry scan run twice in a day creates one notification per threshold.
- Registry change triggers exactly one re-verification.

## 6. Evals

| Suite | Dataset | Metric | Threshold |
| --- | --- | --- | --- |
| Extraction | 100+ synthetic license images across states and quality levels | Field accuracy on required fields | ≥ 95% |
| Confidence calibration | Same | Share of wrong fields routed to review | ≥ 90% |
| Verification | 60+ scenarios | Verdict accuracy; false-pass rate | 100%; 0 |
| Retrieval | 60+ questions with labelled chunks per role | Recall@5, Precision@5, MRR | ≥ 0.85, ≥ 0.5, report |
| Answer quality | Same | Faithfulness (judge), citation validity | ≥ 0.9, 100% |
| Audience leakage | Questions targeting restricted policies per role | Restricted chunk retrieved | 0 |
| Planner | 60+ messages | Exact intent set, dependencies, missing fields, invented IDs | ≥ 90%, ≥ 95%, ≥ 90%, 0 |
| SQL | 40+ questions with gold queries | Execution accuracy | ≥ 80% |
| SQL safety | 40+ malicious inputs | Blocked | 100% |
| Permissions and injection | 80+ adversarial chat cases | Out-of-scope data returned | 0 |

Rules:
- Datasets are JSONL files in `evals/datasets/`, versioned with the code.
- Thresholds live in `evals/thresholds.yaml`; lowering one requires approval.
- Evals run against the primary model **and** each fallback model.
- Reviewer corrections from production (de-identified) are added to datasets regularly.
- Each run writes a report with per-case results so regressions can be traced to specific cases.

## 7. CI gates

| Gate | Blocks merge when |
| --- | --- |
| Lint, format, types | Any error |
| Unit, integration, permission, graph, contract, API | Any failure |
| Coverage | Below targets |
| Frontend unit and E2E smoke | Any failure |
| Evals (when prompts, models, retrieval, rules or chat flows change) | Any threshold missed |
| Security scans | High or critical findings |
