# Debugging

Rule one: **find the root cause before changing code.** A fix without a confirmed cause is a guess, and guesses in this system can hide security or correctness problems.

## 1. Workflow

1. **Reproduce.** Get the exact error, inputs and steps. Write them down. If you cannot reproduce it, say so and gather more evidence before changing anything.
2. **Read the whole error.** Read the full stack trace from the first frame, not just the last line. Note the first frame in our code (`backend/app/...` or `frontend/src/...`).
3. **Trace from the start to the failure point.** Follow the data from where it enters (request, job, graph node) to where it breaks. Identify the file, function and line most likely responsible.
4. **Form hypotheses.** List the possible causes, most likely first.
5. **Verify with evidence.** Confirm or rule out each hypothesis with logs, a debugger, a database query, or a small test. Do not move on until one is confirmed.
6. **Write a failing test** that reproduces the bug.
7. **Fix the root cause** with the smallest clean change. Do not patch the symptom (e.g. adding a null check where the real problem is that the value should never be null).
8. **Check side effects.** Who else calls this code? Could the fix change behaviour elsewhere?
9. **Run the checks.** The new test passes, `make check` passes, evals pass if model behaviour is involved.
10. **Report** using the template below.

## 2. Never do this

- Never change code to "see if it helps" without a hypothesis.
- Never suppress an error, widen an exception handler or add a retry to hide a failure.
- Never weaken a permission check, guardrail, validation or test to make an error go away.
- Never "fix" flaky tests with sleeps.
- Never log PHI to debug. Use IDs, counts and synthetic reproductions.
- Never copy real data into a local environment to reproduce a bug.

## 3. Project-specific checklists

### "User sees no data" or "permission denied" unexpectedly
1. Check the user's row in `users`: status (`active`?), role, org, and employee link for nurses.
2. Check the `authz` action declared on the route and the policy decision.
3. Check RLS session values were set in this transaction (look for the scoped session in the call path).
4. Check the query is not running outside the scoped session (e.g. a new session created in a helper).
5. For views: confirm `security_invoker` is set.

### User cannot sign in, or has the wrong access
1. Find the user in `users` by email (Admin screen or a query with synthetic test data locally).
2. Status: `invited` (never signed in), `expired` (invite too old), `deactivated`?
3. First sign-in: was `email_verified` true and the issuer the configured one?
4. Later sign-ins: do the token's issuer and subject match the stored ones?
5. If `OIDC_APP_ACCESS_GROUP` is set, does the token contain it?
6. Check recent user-administration audit entries for role or status changes.

### Graph run stuck or wrong
1. Find the run's `thread_id` and `graph_version` in `verification_runs`.
2. Inspect the latest checkpoint state for that thread: which node, which values.
3. If paused: is there a pending approval with the right `required_role`? Was the resume call made with the right thread ID?
4. Remember that on resume the paused node runs again from the top; look for side effects before `interrupt()`.
5. Check the job status (queued, running, retried, dead) and its last error.

### Model output wrong or failing
1. From `llm_calls`, find the task, model, prompt version, attempt and fallback flag for the call.
2. Reproduce with the same prompt version and a synthetic input in the eval runner.
3. Check whether validation failed, a repair attempt happened, or a fallback model answered.
4. Fixes to prompts or routes need a new prompt version and passing evals.

### Retrieval misses or leaks
1. Check the policy's status (`active`) and audience.
2. Check the chunk's audience copy matches the policy.
3. Check the embedding model and dimension match the query embedding.
4. Check the score threshold and whether filtered search returned fewer rows than requested.

### Registry checks
1. Check the adapter's normalized result (found, not found, unavailable) and raw status code in the logs.
2. Compare with the recorded fixtures in contract tests.
3. Remember: unavailable must lead to `needs_review`.

### Live updates not showing
1. Confirm the event was published (log entry with run ID).
2. Confirm the SSE connection is open and authorized for that run.
3. Check the polling fallback is working.

## 4. Report template

Use this structure when reporting a bug fix:

| Section | Content |
| --- | --- |
| Symptom | What the user or test saw |
| Root cause | What was actually wrong, with file, function and line |
| Why it happened | The chain from trigger to failure |
| Evidence | The log, query, test or trace that confirmed it |
| Fix | What changed and why this is the smallest correct change |
| Test | The failing test that now passes |
| Side effects | Other code paths affected, and how they were checked |
| Follow-ups | Related risks found but not fixed (with new task IDs) |
