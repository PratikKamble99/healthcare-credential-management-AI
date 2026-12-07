# Error handling and logging

Goal: every failure is either handled safely and explained to the user, or recorded with enough context to find its root cause, without leaking PHI and without ever turning an error into a "pass".

## 1. Principles

1. **Fail closed.** Errors in verification, permissions or model steps end in "needs review" or "not allowed".
2. **Raise domain errors, map at the edge.** Services raise typed errors; only the API layer turns them into HTTP responses.
3. **Never swallow.** Catch an exception only to add context, convert it, retry it, or apply a documented safe default. Always log or re-raise.
4. **One request ID end to end.** It appears in logs, traces, audit entries, job payloads and the error response.
5. **Users get clear, actionable messages. Logs get the details.** Neither gets PHI.

## 2. Error categories

| Category | Examples | HTTP | Retry by client? | Log level |
| --- | --- | --- | --- | --- |
| Validation | Bad field, file too large, wrong type | 400, 413, 415, 422 | No | INFO |
| Authentication | Missing or expired token | 401 | After re-auth | INFO |
| Authorization | Role not allowed | 403 or 404 | No | WARNING (audited) |
| Not found | Unknown or invisible resource | 404 | No | INFO |
| Conflict | Duplicate, version mismatch, already decided | 409 | After refresh | INFO |
| Limit | Rate limit, budget reached | 429 | After `Retry-After` | INFO |
| Dependency | Model, OCR or registry unavailable | 503 | Yes | WARNING |
| Internal | Bug, unexpected state | 500 | No | ERROR |

## 3. Error response format

All errors use RFC 9457 problem details with these members:

| Member | Meaning |
| --- | --- |
| `type` | Stable URI for the error code, e.g. `https://errors.hc-credentials/approval-already-decided` |
| `title` | Short, human-readable summary |
| `status` | HTTP status |
| `detail` | Plain-language explanation and what to do next; no PHI, no stack traces |
| `code` | Stable machine code from the catalogue below |
| `request_id` | For support and log lookup |
| `errors` | For 422: list of `{ field, message }` |
| `retryable` | Whether trying again later may succeed |

## 4. Error code catalogue

| Code | Status | When |
| --- | --- | --- |
| `malformed_request` | 400 | Request could not be read (framework-level) |
| `validation_failed` | 422 | Field validation errors |
| `file_too_large` | 413 | Upload over the limit |
| `file_type_not_allowed` | 415 | Content type not in the allow-list |
| `file_rejected` | 422 | The malware scan flagged the upload |
| `not_authenticated` | 401 | Missing or invalid token |
| `user_not_registered` | 403 | Signed in at the identity provider, but no Admin has added this person |
| `invite_expired` | 403 | First sign-in after the invitation expired |
| `email_not_verified` | 403 | First sign-in with an unverified email |
| `user_deactivated` | 403 | Account deactivated by an Admin |
| `mfa_required` | 403 | Admin request whose token does not show multi-factor sign-in (`amr` claim) |
| `not_allowed` | 403 | Role may not perform the action |
| `not_found` | 404 | Missing or not visible |
| `method_not_allowed` | 405 | HTTP method not supported on this path |
| `duplicate` | 409 | Unique constraint (e.g. employee email) |
| `version_conflict` | 409 | Optimistic lock mismatch |
| `approval_already_decided` | 409 | Second decision on an approval |
| `idempotency_mismatch` | 409 | Same key, different body |
| `action_not_allowed` | 422 | Approval action not in `allowed_actions` |
| `comment_required` | 422 | Override or rejection without comment |
| `self_change_not_allowed` | 422 | Admin tried to change their own role or deactivate themselves |
| `last_admin` | 422 | Change would leave no active Admin |
| `employee_already_linked` | 409 | Employee is already linked to another user |
| `wrong_status` | 409 | The record's status does not allow this action (e.g. reactivating a user who is not deactivated) |
| `rate_limited` | 429 | Per-user rate limit |
| `budget_exceeded` | 429 | Token or cost budget reached |
| `dependency_unavailable` | 503 | Model, OCR or registry down after retries; malware scanner down or not answering (upload refused) |
| `internal_error` | 500 | Anything unexpected |

New codes are added here first, then in code.

## 5. Logging

### Format and fields

Structured JSON through structlog. Every entry carries: `timestamp`, `level`, `event`, `request_id`, `trace_id`, `org_id`, `user_id` (internal UUID, never email), `role`, `module`, plus event-specific fields.

### Levels

| Level | Use for |
| --- | --- |
| DEBUG | Local diagnosis only; disabled outside local |
| INFO | Normal milestones: run started, approval decided, job finished |
| WARNING | Handled problems: retries, fallbacks, denials, dependency degraded |
| ERROR | Failures needing attention: unhandled exceptions, dead-lettered jobs |
| CRITICAL | Data integrity or security events: RLS context missing, audit write failed |

### What never goes in logs

Names, emails, phone numbers, addresses, dates of birth, license numbers, document text, extracted field values, prompts, model responses, SQL results. A masking processor runs on every log entry as a safety net, but code must not rely on it: log IDs and counts, not content.

### Exceptions

- Log the exception once, at the boundary that handles it, with the stack trace.
- Exception messages raised by our code must not include PHI (they may end up in logs).
- Third-party exceptions from adapters are wrapped in our own types, keeping the original as the cause.

## 6. Retries

| Where | Policy |
| --- | --- |
| LLM gateway | Transient errors (rate limit, 5xx, timeout): up to 2 retries with exponential backoff and jitter, honouring `Retry-After`; then fallback model. Permanent errors (bad request, too long, refusal): no retry, go to fallback or safe default. SDK-level retries are disabled |
| Structured output | One repair attempt with the validation error; then fallback; then safe default |
| Registry adapters | 1 retry after a short wait, 5 s timeout each; then `unavailable` |
| OCR | 2 retries; then extraction continues with the LLM only and confidence is capped |
| Jobs | Up to `JOB_MAX_ATTEMPTS` with backoff; then status `dead` and an ERROR log |
| Database | No automatic retry of business transactions except serialization failures (retried once) |

**Retry only in one layer** for each call, so attempts don't multiply.

## 7. Safe defaults when a model step fails

| Step | Safe default |
| --- | --- |
| Planner | Ask the user to rephrase; no tasks run |
| Thread summarization | Skip this turn; keep the full history |
| Extraction | Send to HR review with blank fields and the document |
| Verdict | Never model-based; not applicable |
| SQL generation | "I couldn't answer that from the data I can access." |
| Policy answer | Show the matching policy excerpts without a written answer |
| Compliance answer | Show retrieved excerpts and data findings without a written answer |
| Report draft | Report with findings table only, marked "narrative unavailable"; still needs sign-off |

## 8. Graph and job failures

| Situation | Handling |
| --- | --- |
| Node raises after retries | Run status `failed_system`; event `failed_system` with `retryable`; checkpoint kept so an operator can resume |
| Worker crashes mid-run | Job is retried; nodes are idempotent; graph resumes from the last checkpoint |
| Resume with an unknown graph version | Refuse to resume; alert; operator migrates or closes the thread |
| Approval expired | Status `expired`; run stays `awaiting_review`; notification to the role's queue |
| Outbox dispatch fails | Retried with backoff; `last_error` stored; alert after max attempts |

## 9. Frontend error handling

| Case | UI behaviour |
| --- | --- |
| 401 | Silent token refresh once, then redirect to sign-in |
| 403 `user_not_registered`, `invite_expired`, `user_deactivated` | Full-page message explaining the account state and to contact an Admin |
| 403, 404 | "You don't have access to this, or it doesn't exist." No detail about which |
| 409 | Explain and offer refresh (e.g. "Someone already decided this review.") |
| 422 | Show field errors next to fields |
| 429 | Show when to try again |
| 503 | "This service is temporarily unavailable. Your upload is saved and will continue." where true |
| 500 | Generic message with the request ID for support |
| SSE disconnect | Reconnect with backoff; fall back to polling every 3 seconds |
