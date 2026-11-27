# Glossary

Shared terms used across the docs. Keep definitions short; link to the ADR or doc that owns the detail.

| Term | Meaning |
| --- | --- |
| **Confirmed write** | A write action that pauses for explicit human confirmation before it runs. The planner may propose it, but nothing is written until the same user confirms the card (ADR-012, ADR-026). |
| **Frozen approval payload** | The exact parameters of a confirmed action, captured when the confirmation card is shown and consumed unchanged at execute, so what runs equals what was approved. Source of truth is the LangGraph checkpoint (ADR-026). |
| **Fresh identity at resume** | When a paused graph resumes, the `Principal` is re-derived from the confirming request's token and re-authorized at execute time — a deactivated or re-roled user's confirmation is refused (ADR-026, ADR-024). |
| **RLS boundary** | The set of data a query can reach only through a scoped DB session with org/role/user session values set. Every store, including the LangGraph checkpoint, sits inside it (rule 2, ADR-004, ADR-027). |
| **Scoped checkpoint session** | Running the LangGraph Postgres checkpointer on the request's scoped transaction so its reads and writes are subject to RLS; org is stamped by a column default so the library needs no changes (ADR-027). |
| **Audience** | The set of roles allowed to read a policy. Stored on `policies` and denormalized onto `policy_chunks`; retrieval filters by it and RLS enforces it (`DATABASE.md`, `AUTH.md §4`). |
| **View drift** | A schema change that leaves a SQL-tool view exposing a column it should not, or missing one the model expects. Guarded by explicit view columns and a column-snapshot test (ADR-025, `SECURITY.md §3`). |
| **Frozen vs live at execute** | At execute of a confirmed action, the *action* is frozen (immutable payload) while *identity and authorization* are evaluated live (ADR-026). |
