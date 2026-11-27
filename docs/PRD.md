# PRD — Healthcare Credentials Management System

| | |
| --- | --- |
| Status | Draft v1 |
| Scope | One healthcare organization (pilot), real users and real data |
| Owner | Product owner (TBD) |

## 1. Problem

Hospitals must prove every clinician holds valid, current licenses and certifications for their role. Today HR checks documents by hand, looks up each license on board websites, tracks expiry dates in spreadsheets, and assembles compliance reports manually. This is slow, error-prone, and gaps are often found late, during audits.

## 2. Goals

1. Cut the time to verify a new credential from days to minutes, with people reviewing only uncertain or failed cases.
2. Never mark an invalid credential as verified (false-pass rate of zero).
3. Give each role instant, correctly scoped answers about policies, credentials and compliance.
4. Produce audit-ready compliance reports with a full trail of who decided what and why.

## 3. Non-goals

- Replacing the hospital's HR system of record or payroll.
- Clinical decision support or any medical advice.
- Primary-source verification for professions other than nursing in the first release (physicians, therapists come later).
- Multi-organization tenancy in the first release (the data model supports it; the product does not expose it).

## 4. Users

| Persona | Needs | Pain today |
| --- | --- | --- |
| HR specialist | Onboard staff fast; know who is missing what | Manual lookups, chasing documents, spreadsheets |
| Nurse | Know own credential status and renewal dates; understand policy | Unclear requirements, surprise expiry |
| Compliance Officer | Confidence the organization is compliant; audit evidence; policy upkeep | Late discovery of gaps; manual report building |
| Admin (IT or HR systems lead) | Give the right people the right access quickly; remove access the moment people leave | Access requests by email; no record of who granted what |

## 5. Features and user stories

Priority: **P0** = required for pilot, **P1** = required for full rollout, **P2** = later.

### F1. Sign-in and role-scoped access (P0)

- **US-1.1** As any user, I sign in with my organization account so I don't manage another password.
- **US-1.2** As any user, I only see data and features my role allows.

Acceptance criteria:
- Given a person an Admin has added with a role, when they sign in with their organization account, then they land on that role's home screen.
- Given a person who has not been added by an Admin, whose invitation has expired, or whose account is deactivated, when they sign in, then access is denied with a clear message and the attempt is audited.
- Given a nurse, when they request another employee's record by any route (UI, API, chat, SQL), then they receive "not allowed" or no data, and nothing about the other record is revealed.

### F2. Employee onboarding (P0)

- **US-2.1** As HR, I create an employee record with name, contact, job role, department, hire date and NPI (optional).
- **US-2.2** As HR, I can onboard through the chatbot, which asks for missing fields one at a time and confirms before saving.

Acceptance criteria:
- Required fields are validated; duplicate email in the organization is rejected with a clear message.
- The chatbot never creates a record without an explicit confirmation from the same HR user.
- The new employee shows a "missing credentials" list based on their job role.

### F3. Document upload and verification (P0)

- **US-3.1** As HR, I upload a license or certificate for an employee from a form and see verification progress live.
- **US-3.2** As HR, I upload the same way through the chatbot.
- **US-3.3** As HR, I see the result with every check and its outcome.

Acceptance criteria:
- Accepted files: PDF, PNG, JPEG, up to 10 MB, checked by content not just extension. Others are rejected with the reason.
- Within 2 minutes (excluding human review time) for 95% of uploads, the run reaches pass, fail, needs review, or awaiting HR review.
- Checks performed: required fields present; not expired; expiring within 60 days (warning); credential type relevant to job role; name matches employee; found, matching and active in the government registry; license number not used by another employee.
- Registry unavailable results in "needs review", never pass.
- Form and chat uploads produce identical results for the same file.

### F4. Human review (P0)

- **US-4.1** As HR, when extraction confidence is low, I see the document beside the extracted fields with weak fields highlighted, and I can approve, correct or reject.
- **US-4.2** As a Compliance Officer, I review failed or uncertain verifications, see every check, and confirm the failure, override with a written reason, or request a re-upload.
- **US-4.3** As HR or Compliance Officer, I have a queue of items waiting for my role.

Acceptance criteria:
- A run pauses until a person with the required role decides; it then resumes from where it stopped.
- The uploading HR user is taken straight to the review screen; any HR user can complete it from the queue.
- Overrides require a comment. Corrections keep the original value, the new value and who changed it.
- The first decision wins; a second decision on the same item returns "already decided".

### F5. Credential dashboard (P0)

- **US-5.1** As HR or Compliance Officer, I see counts and lists of verified, failed, needs-review, expiring within 60 days, and missing required credentials, filterable by department and job role.
- **US-5.2** As a Nurse, I see my own credentials, status and days to expiry.

### F6. Policy library and policy Q&A (P0)

- **US-6.1** As a Compliance Officer, I upload a policy document, set which roles may read it, and it becomes searchable.
- **US-6.2** As HR, a Nurse or a Compliance Officer, I ask a policy question and get an answer with links to the exact policy sections used.

Acceptance criteria:
- Answers only use policies whose audience includes the user's role.
- Every answer cites at least one policy section; if nothing relevant is found, the assistant says so instead of guessing.
- Answers on policy or compliance include a disclaimer that this is not legal or medical advice.
- A new policy version supersedes the old one for retrieval; the old version remains for audit.

### F7. Organization Q&A (P1)

- **US-7.1** As HR or Compliance Officer, I ask questions like "How many RNs have licenses expiring in the next 30 days?" and get an answer plus the query used.

Acceptance criteria:
- Queries are read-only, limited to approved views for the role, row-limited and time-limited.
- Nurses do not get this feature; they use "my credentials" instead.

### F8. Compliance Q&A and reports (P1)

- **US-8.1** As a Compliance Officer, I ask compliance questions grounded in policies and current credential data.
- **US-8.2** As a Compliance Officer, I generate a compliance report for a department or job role, review it, and sign it off.

Acceptance criteria:
- Report findings (who is missing or expiring what) are computed from data, not written by the model.
- Every statement in the report narrative cites a policy or a finding.
- A report is not final until signed; signing records who and when; rejected drafts keep the comment.

### F9. Chatbot behaviour (P0 for policy Q&A and uploads, P1 for the rest)

- **US-9.1** As HR, a Nurse or a Compliance Officer, I can ask several things in one message and get one combined answer.
- **US-9.2** As a chat user, when I ask for something my role can't do, I'm told politely what I can do instead.

Acceptance criteria:
- Up to 3 requests per message are handled; read requests are answered together; write actions run one at a time with confirmation.
- Allowed parts of a mixed request are still answered.
- Conversation history is private to each user and session.

### F10. Continuous monitoring and alerts (P1)

- **US-10.1** As HR, I'm alerted before credentials expire (60, 30 and 7 days).
- **US-10.2** As a Compliance Officer, I'm alerted when a registry reports a status change (for example, discipline or lapse), and the credential is re-verified automatically.

Acceptance criteria:
- Alerts appear in-app; emails contain only a link, never PHI.
- Scheduled jobs are safe to run twice without duplicate alerts.

### F11. Audit trail (P0)

- **US-11.1** As a Compliance Officer, I can see who uploaded, reviewed, overrode, signed or viewed sensitive items, and when.

Acceptance criteria:
- Every tool call, decision, override, sign-off and document preview is recorded in an append-only log.
- Audit entries never contain raw PHI.

### F12. User administration (P0)

- **US-12.1** As an Admin, I add a person to the organization by email, choose their role, and for nurses link them to their employee record.
- **US-12.2** As an Admin, I change a user's role or deactivate them, and the change applies immediately.
- **US-12.3** As an Admin, I see every user with their role, status and last sign-in, and the history of access changes for each.

Acceptance criteria:
- New users start as **invited** and become **active** the first time they sign in with a verified email that matches the invitation. Invitations expire after a configurable number of days and can be re-sent.
- Adding a Nurse requires linking an employee record; an employee can be linked to at most one user.
- A role change or deactivation takes effect on the user's next request, without waiting for their sign-in to expire.
- An Admin cannot change their own role or deactivate themselves. The last active Admin cannot be demoted or deactivated.
- Granting the Admin role notifies all other Admins.
- Admins cannot see credentials, documents, verification results, approvals, reports, policies or chat. The employee lookup used for linking shows only name, job role and department.
- Every user administration action is audited with who did it, what changed, and the old and new values.

## 6. Non-functional requirements

| Area | Requirement |
| --- | --- |
| Correctness | False-pass rate 0 on the verification eval set and in shadow-mode comparison |
| Extraction | ≥ 95% field accuracy on required fields (real-document sample) |
| Retrieval | Recall@5 ≥ 0.85 on the policy eval set; zero audience leaks |
| Performance | Non-model API requests: 95% under 500 ms. Verification: 95% under 2 minutes excluding human wait |
| Availability | 99.9% during business hours (pilot target) |
| Security | Role scope enforced in API, tools, retrieval and database; PHI never in logs |
| Auditability | Every verdict explainable from stored checks, inputs, model and prompt versions and decisions |
| Accessibility | WCAG 2.2 AA for all screens |
| Cost | Cost per verification and per chat turn tracked; budgets configurable |

## 7. Success metrics (pilot)

| Metric | Target |
| --- | --- |
| Median time from upload to final verdict (excluding human wait) | < 5 minutes |
| Share of uploads needing human review | < 25% after 4 weeks |
| Reviewer agreement with system verdicts | ≥ 98% |
| Credentials found expired during audit that the system missed | 0 |
| HR time spent per credential | –70% versus baseline |

## 8. Release plan (product view)

1. **Shadow mode:** the system runs beside the manual process; results are compared, not used.
2. **Pilot:** one department uses system verdicts, with reviewers checking every result at first.
3. **Rollout:** all departments, chat, reports and monitoring.

## 9. Open questions

1. Which identity provider is used, and should sign-in also require an app-access group?
2. Document and chat-history retention periods?
3. Agreement rate required to leave shadow mode?
4. Who owns the Nursys e-Notify institution account?
5. Which non-nursing credentials (BLS, ACLS, TB test) need registry checks versus document-only checks?
