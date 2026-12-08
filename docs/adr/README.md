# Architecture Decision Records

Format: Context · Decision · Alternatives · Consequences. Status: Proposed → Accepted / Superseded.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-modular-monolith.md) | Modular monolith with Clean Architecture modules | Accepted |
| [0002](0002-agents-as-services-langgraph-for-workflows.md) | Agents as typed services; LangGraph only for interruptible workflows | Accepted |
| [0003](0003-postgres-only-at-mvp.md) | Postgres for queue, checkpoints and cache at MVP (no Redis) | Accepted |
| [0004](0004-cv-structured-content-and-latex-templates.md) | Structured CV content + Jinja-LaTeX templates + sandboxed Tectonic | Accepted |
| [0005](0005-job-sources-official-apis-only.md) | Job sources limited to official APIs, ATS boards and user URLs | Accepted |
| [0006](0006-assisted-apply-before-automation.md) | Assisted apply before form automation; no third-party credentials | Accepted |
| [0007](0007-tenant-isolation-rls.md) | Tenant isolation: scoped repositories + Postgres RLS | Accepted |
| [0008](0008-sign-in-with-google.md) | Sign in with Google without email-based account linking | Accepted |
| [0009](0009-knowledge-facts-as-validated-json.md) | Professional facts in one table, validated per kind | Accepted |
| [0010](0010-document-storage-and-processing.md) | Uploaded documents on a local volume, scanned and parsed in isolation | Accepted |
| [0011](0011-ai-cv-extraction.md) | Reading CVs with Claude: consent, grounded quotes, suggestions only, per-user budget | Accepted |
| [0012](0012-job-discovery.md) | Job discovery: per-user postings, ATS board APIs, safe page reading, daily runs | Accepted |
| [0013](0013-deterministic-matching.md) | Deterministic, explainable matching from confirmed facts | Accepted |
| [0014](0014-deterministic-application-builder.md) | Application builder: selection, not writing; a truth gate; review before approval | Accepted |
| [0015](0015-application-tracking.md) | Application tracking: a code-defined state machine, events as history, manual submission only | Accepted |
| [0016](0016-data-export-and-account-deletion.md) | Data export from a checked data map; immediate account deletion through a purge function | Accepted |
| [0017](0017-gmail-and-outreach-drafts.md) | Gmail connection with envelope-encrypted tokens; template outreach; every send approved | Accepted |
