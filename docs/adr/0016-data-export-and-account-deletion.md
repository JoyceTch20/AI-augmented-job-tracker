# ADR-0016: Data export and account deletion

- Status: Accepted
- Date: 2026-12-08
- Phase: 5
- Refines: retention and deletion in [04-data-model §6](../04-data-model.md#6-retention--deletion)
  and data subject rights in [06-security](../06-security.md)

## Context
The settings page must let you take all your data with you and delete your account (GDPR
articles 15, 17 and 20). Three facts shape the design:

1. **The app role cannot delete most history.** Drafts, events, audit rows and revisions are
   append-only for the role the API uses. Deletion needs a narrow, privileged path.
2. **Data is spread over 30 tables and a file volume.** A new table that forgets the export is
   a silent compliance gap.
3. **There is no email sending yet** (Phase 6), so the planned "confirmation email, hard delete
   within 30 days" cannot be built as designed.

## Decision

### Export: one ZIP, built on request
- `GET /me/export` returns a ZIP with `data.json` (every row of yours, table by table) and
  `files/` (your uploaded files that passed the scan, and the PDFs of your drafts).
- What is exported is a **data map in code** (`account.domain.datamap`): each table is either
  exported, with the columns left out (password hash, session token hashes, internal hash
  chain), or listed as not exported with the reason (queue internals, rate-limit counters).
  **A test reads the live schema and fails if any table with a `user_id` column is in
  neither list.**
- Rows are read with your tenant set (row-level security) and an explicit `user_id` filter.
- Limited to 5 exports per day; each export is written to the audit log.

### Deletion: immediate, after confirming identity
- `POST /me/deletion` needs a recent sign-in confirmation (like sensitive permission changes)
  and your email address typed back.
- In order:
  1. Mark the account deleted (`status = deleted`, `deleted_at`) and revoke every session. From
     here nobody can sign in.
  2. Write `account.deleted` to the audit log.
  3. Call `purge_user()`, a `SECURITY DEFINER` database function owned by the migration role.
     It refuses unless the id is the current tenant and the account is marked deleted. It
     removes the user's LangGraph checkpoints (they have no `user_id`), then deletes the user
     row; every other table cascades.
  4. Delete the user's file folder. A failure here leaves unreachable bytes, never rows
     pointing at missing files; it is logged.
- The audit log keeps its rows (it has no foreign key to users). After deletion they carry
  only a random id that nothing links to a person: that is the pseudonymisation planned in the
  data model.
- **Deviation:** deletion is immediate instead of "within 30 days, with a confirmation email".
  Immediate is stricter for the user. The confirmation email comes with Gmail sending in
  Phase 6 or a transactional email provider in Phase 9.
- There are no third-party tokens to revoke yet: Google sign-in stores only the account id.
  When Gmail tokens exist (Phase 6), revocation at the provider becomes step 0.

### Integrations and usage are read-only views
- `GET /settings/integrations` lists what is connected or configured (Google sign-in, Gmail
  planned, AI provider, PDF compiler, malware scanner) without exposing any secret or path.
- Usage reuses `GET /ai/status` (AI spend against the monthly budget).

## Consequences
- A queued background job for a deleted user finds nothing and ends; this is logged, not
  retried.
- The export is built in memory; at MVP volumes (10 MB per file, a few dozen files) that is
  acceptable. Large accounts would need a background export with a download link.

## Alternatives considered
- **Soft delete only.** Rejected: it keeps personal data with no purpose.
- **Granting DELETE on every table to the app role.** Rejected: it would weaken the
  append-only guarantees for every request, to serve one rare operation.
- **Export from each module's API.** Rejected: thirty calls, and no single place to check that
  nothing is missing.
