# 04 — Data Model

> Status: Draft · PostgreSQL 16 + pgvector · Migrations: Alembic · Related: ADR-0007 (RLS)

## 1. Conventions
- Primary keys: `uuid` (UUIDv7 for time-ordering).
- Every user-owned table has `user_id uuid not null` + RLS policy `user_id = current_setting('app.user_id')::uuid`.
- Timestamps: `created_at`, `updated_at` (`timestamptz`). Soft delete only where retention requires it (`deleted_at`). Otherwise hard delete plus audit entry.
- **Provenance mixin** on every professional fact table:
  `provenance` (enum: user_provided | document_extracted | ai_inferred | user_validated), `source_document_id` (nullable FK), `source_span` (jsonb: page/offset), `confidence` (numeric 0–1, for extracted/inferred), `validated_at`, `validated_by`.
- **Fact revisions:** `fact_revisions` (append-only) stores every change `{table, row_id, before, after, actor (user|agent:<name>), reason}`. Rule enforced in the repository layer: an agent **cannot** update a row whose provenance is `user_provided` or `user_validated`. It can only create a *suggestion* (`fact_suggestions`).
- Enums as Postgres enums for stable sets (status); `text` + check constraint for sets expected to grow.

## 2. Entity-relationship diagram (MVP + P2)

```mermaid
erDiagram
  USERS ||--o| PROFILES : has
  USERS ||--o{ SESSIONS : has
  USERS ||--o{ OAUTH_IDENTITIES : signs_in_with
  USERS ||--o{ INTEGRATIONS : connects
  USERS ||--o{ PERMISSION_POLICIES : configures
  USERS ||--o{ DOCUMENTS : uploads
  DOCUMENTS ||--o{ DOCUMENT_VERSIONS : versions

  PROFILES ||--|| JOB_PREFERENCES : has
  USERS ||--o{ EXPERIENCES : has
  EXPERIENCES ||--o{ ACHIEVEMENTS : has
  USERS ||--o{ EDUCATIONS : has
  USERS ||--o{ PROJECTS : has
  USERS ||--o{ USER_SKILLS : has
  SKILLS ||--o{ USER_SKILLS : referenced_by
  USER_SKILLS ||--o{ SKILL_EVIDENCE : supported_by
  USERS ||--o{ CERTIFICATIONS : has
  USERS ||--o{ LANGUAGES : speaks
  USERS ||--o{ COMPANY_PREFERENCES : lists
  USERS ||--o{ FACT_SUGGESTIONS : reviews
  USERS ||--o{ KNOWLEDGE_CHUNKS : indexed_as

  JOB_SOURCES ||--o{ JOB_SIGHTINGS : produces
  JOB_POSTINGS ||--o{ JOB_SIGHTINGS : seen_as
  COMPANIES ||--o{ JOB_POSTINGS : posts
  JOB_POSTINGS ||--o| JOB_REQUIREMENTS : extracted_to
  USERS ||--o{ USER_JOBS : tracks
  JOB_POSTINGS ||--o{ USER_JOBS : appears_in
  USER_JOBS ||--o{ MATCH_RESULTS : scored_by
  SCORING_CONFIGS ||--o{ MATCH_RESULTS : uses

  USER_JOBS ||--o| APPLICATIONS : becomes
  APPLICATIONS ||--o{ APPLICATION_EVENTS : history
  APPLICATIONS ||--o{ INTERVIEWS : has
  APPLICATIONS ||--o{ NOTES : has
  APPLICATIONS ||--o{ GENERATED_DOCUMENTS : uses
  CV_TEMPLATES ||--o{ GENERATED_DOCUMENTS : renders
  GENERATED_DOCUMENTS ||--o| DOCUMENTS : pdf_stored_as

  USERS ||--o{ CONTACTS : "owns (P2)"
  COMPANIES ||--o{ CONTACTS : employs
  CONTACTS ||--o{ CONTACT_EMAILS : has
  CONTACTS ||--o{ OUTREACH_MESSAGES : receives
  APPLICATIONS ||--o{ OUTREACH_MESSAGES : relates_to

  USERS ||--o{ WORKFLOW_RUNS : runs
  WORKFLOW_RUNS ||--o{ WORKFLOW_STEPS : has
  WORKFLOW_RUNS ||--o{ APPROVAL_REQUESTS : raises
  WORKFLOW_RUNS ||--o{ LLM_CALLS : spends
  USERS ||--o{ AUDIT_LOG : subject_of
```

## 3. Tables (key columns)

### Identity & governance
| Table | Key columns |
|---|---|
| `users` | id, email (citext, unique), password_hash (argon2id, nullable for OIDC-only), display_name, locale, role (`user`/`admin`), status, email_verified_at, deleted_at |
| `sessions` | id, user_id, token_hash (SHA-256 of the opaque cookie token, unique), csrf_hash, created_at, last_seen_at, idle_expires_at, absolute_expires_at, revoked_at, reauth_at, user_agent (truncated, display only). No RLS: read before the tenant is known; queries filter on user_id |
| `user_identities` | id, user_id, provider (`google`), subject (provider `sub`), email_at_link, created_at; unique (provider, subject). No RLS, same reason |
| `rate_limit_counters` | key (SHA-256 of e.g. `login_fail\|<email>` or `ip\|login\|<ip>`), window_start, count. Fixed windows; no personal data |
| `integrations` | id, user_id, provider (`gmail`, `france_travail`, …), status (`connected`/`expired`/`revoked`/`error`), scopes text[], token_ciphertext (bytea), token_key_id, expires_at, last_checked_at |
| `permission_policies` | id, user_id, action (e.g. `email.send`, `application.submit`, `job_source.read`), level (`read`/`draft`/`write`/`send`), mode (`deny`/`ask_each_time`/`allow`), constraints jsonb (e.g. max per day) |
| `approval_requests` | id, user_id, run_id, action, payload jsonb, payload_sha256, preview jsonb (rendered email, screenshot doc id), status (`pending`/`approved`/`rejected`/`expired`/`executed`/`failed`), expires_at, decided_at, executed_at, decision_note |
| `audit_log` | id (bigserial), user_id, actor (`user`/`agent:<name>`/`system`), action, target_type, target_id, outcome, approval_request_id, request_id, ip_hash, data jsonb, created_at. **Append-only** (no UPDATE/DELETE grants; hash-chained `prev_hash`) |
| `llm_calls` | id, user_id, run_id, purpose, provider, model, input_tokens, output_tokens, cost_micros, latency_ms, cache_hit, created_at |

### Profile & knowledge (User Profile Memory + Professional Knowledge Memory)
As built in Phase 1 ([ADR-0009](adr/0009-knowledge-facts-as-validated-json.md)): one `facts` table validated per kind in the domain, instead of one table per kind.

| Table | Key columns |
|---|---|
| `profiles` | user_id (PK), data jsonb (`ProfileFields`: names, headline, summary, public email, phone, LinkedIn/website URLs, city, country ISO-2, relocation, work authorisation), updated_at |
| `job_preferences` | user_id (PK), data jsonb (`PreferenceFields`: objectives, target titles, industries, seniority[], contract types[], remote policy, locations [{label, radius_km}], salary min/currency/period, preferred/excluded companies), updated_at |
| `facts` | id, user_id, kind (`experience`/`achievement`/`education`/`project`/`skill`/`certification`/`language`), parent_id (achievement → experience, composite FK with user_id, cascade), data jsonb (per-kind schema), provenance, source_document_id (composite FK → documents, set null on delete), source_span jsonb, confidence, validated_at, created_at, updated_at. Unique: lower(skill name), language, per user |
| `fact_suggestions` | id, user_id, kind, target_id (nullable = new fact; cascade), proposed jsonb, reason, provenance, source_document_id, source_span, confidence, status (`pending`/`accepted`/`rejected`), created_by (`agent:*` only), decided_at, fact_id |
| `fact_revisions` | bigserial id, user_id, entity (`fact`/`profile`/`preferences`), entity_id, op (`create`/`update`/`validate`/`delete`), actor, before/after jsonb, reason, created_at. **Append-only**: the app role has SELECT/INSERT only |

Deferred: global `skills` + `skill_evidence` (Phase 3, with matching), `company_preferences` as a table (lists in `job_preferences` for now), `knowledge_chunks` embeddings (Phase 3).

### Documents
As built in Phase 1 ([ADR-0010](adr/0010-document-storage-and-processing.md)):

| Table | Key columns |
|---|---|
| `documents` | id, user_id, kind (`cv`/`certificate`/`evidence`/`other`; generated documents come in Phase 4), title, current_version_id, created_at, updated_at |
| `document_versions` | id, document_id (composite FK with user_id, cascade), user_id, version_no, storage_key, filename (sanitised), media_type (sniffed), size_bytes, sha256, scan_status (`pending`/`clean`/`infected`/`failed`), scan_engine, scan_signature, scanned_at, text_status (`not_applicable`/`pending`/`done`/`failed`), text_key, text_chars, text_error, created_by, created_at. Check: text only after a clean scan |

### AI extraction
As built in Phase 1 part B ([ADR-0011](adr/0011-ai-cv-extraction.md)):

| Table | Key columns |
|---|---|
| `ai_consents` | user_id (PK), granted_at, notice_version. Withdrawal deletes the row (audited) |
| `llm_calls` | id, user_id, purpose, model, request_id, input/output/cache_read/cache_write tokens, cost_microusd, outcome, created_at. Append-only for the app role; never the prompt or the output |
| `extraction_runs` | id, user_id, document_id (composite FK, cascade), version_id, status (`queued`/`running`/`done`/`failed`), proposed_count, dropped_count, error, llm_call_id, created_at, finished_at. Partial unique index: one active run per version |
| `fact_suggestions` (added) | parent_suggestion_id: composite FK (with user_id) to the experience suggestion an achievement was found under |

### Jobs & matching (global vs per-user)
**As built in Phase 2** ([ADR-0012](adr/0012-job-discovery.md)): postings are **per user**, not
global, and every jobs table has row-level security.

| Table | Key columns |
|---|---|
| `job_boards` | id, user_id, kind (`greenhouse`/`lever`/`ashby`), token (unique per user, case-insensitive), name, enabled, last_run_at, last_error, last_count |
| `job_postings` | id, user_id, title, company, company_norm, description (plain text, ≤ 50 000 chars), fingerprint (unique per user), simhash bigint, location, remote (`onsite`/`hybrid`/`remote`/`unknown`), employment_type, apply_url, posted_at, status (`open`/`closed`), decision (`new`/`shortlisted`/`dismissed`), starred, discovered_via, first_seen_at, last_seen_at |
| `job_sightings` | id, user_id, posting_id (composite FK with user_id), source, external_id (unique per user and source), source_url, source_ref (board token), collected_at, last_seen_at |
| `discovery_runs` | id, user_id, trigger (`manual`/`scheduled`), status (`running`/`done`/`failed`), boards, fetched, new, updated, filtered_out, closed, errors jsonb, created_at, finished_at |

The app role cannot delete postings (they are closed instead). `due_discovery_users(older_than,
limit)` is a security-definer function that returns only the ids of users whose daily search
is due.

**Matching, as built in Phase 3** ([ADR-0013](adr/0013-deterministic-matching.md)):

| Table | Key columns |
|---|---|
| `job_postings` (added) | match_score (0 to 100, check constraint), match_confidence; index for sorting by score |
| `match_results` | id, user_id, posting_id (composite FK with user_id, cascade; unique per user and posting), score, confidence, preset, result jsonb, profile_hash, posting_hash, created_at, updated_at |
| `match_settings` | user_id (PK), preset, updated_at |

Both new tables have RLS; the app role can select, insert and update, not delete. Requirements
are read from the posting when matching and stored inside `result`, not in their own table.

The planned design below (global postings, requirements, scoring configs) is not built. It is
kept for reference.

| Table | Scope | Key columns |
|---|---|---|
| `job_sources` | global | id, kind, name, enabled, config jsonb, rate_limit, tos_reviewed_at |
| `companies` | global | id, name, normalized_name, domain, ats_kind, ats_board_token, careers_url |
| `job_postings` | **global** | id, company_id, title, normalized_title, location jsonb, remote enum, contract enum, seniority, salary jsonb, description_md, description_sha256, simhash bigint, language, apply_url, apply_method, posted_at, expires_at, status (`open`/`closed`/`unknown`), extraction_confidence |
| `job_sightings` | global | id, posting_id, source_id, external_id, source_url, collected_at, raw_storage_key |
| `job_requirements` | global | posting_id, required_skills jsonb, preferred_skills jsonb, min_years, education_req, languages_req, responsibilities jsonb, eligibility jsonb, extractor_version |
| `user_jobs` | per-user | id, user_id, posting_id, status (`discovered`/`analyzed`/`qualified`/`dismissed`), discovered_via (`search`/`manual_url`), dismissed_reason, starred |
| `scoring_configs` | global + per-user override | id, user_id (nullable), name, version, weights jsonb, thresholds jsonb |
| `match_results` | per-user | id, user_job_id, user_id, scoring_config_id, score, confidence, result jsonb (`MatchResult`), profile_snapshot_hash, created_at |

> Note: user-submitted URLs may point to non-public postings. These are flagged `visibility = private_to_user` and excluded from cross-user sharing.

### Applications & documents generation (Operational Workflow Memory)
| Table | Key columns |
|---|---|
| `applications` | id, user_id, user_job_id, status (see state machine), apply_method, apply_url, submitted_at, submission_evidence_doc_id, source_of_submission (`manual`/`automated`) |
| `application_events` | id, application_id, user_id, from_status, to_status, actor, reason, created_at |
| `interviews` | id, application_id, user_id, scheduled_at, kind, interviewers jsonb, notes, outcome |
| `notes` | id, user_id, application_id, body |
| `cv_templates` | id, user_id (nullable = system), name, engine (`jinja-latex`), source_storage_key, schema_version, preview_doc_id, status |
| `generated_documents` | id, user_id, application_id, kind (`cv`/`letter`/`answers`), version_no, content jsonb (`CvContent` / `LetterContent`), template_id, language, pdf_document_version_id, validation_report jsonb, pdf_checks jsonb, status (`draft`/`validated`/`approved`/`superseded`), parent_version_id |

**As built in Phase 4** (migration `0010`, [ADR-0014](adr/0014-deterministic-application-builder.md)): instead of `generated_documents` and `cv_templates`:

| Table | Key columns |
|---|---|
| `application_drafts` | id, user_id, posting_id (composite FK to the user's own posting), language, template, max_pages, status (`building`/`review`/`approved`/`failed`/`discarded`), run_id, error, approved_cv_version_id, approved_letter_version_id, approved_at. One live draft per posting (partial unique index). An approved draft must name both versions (check). |
| `draft_versions` | id, user_id, draft_id (composite FK), kind (`cv`/`letter`), number, edited, content jsonb, content_sha256, validation jsonb, render_status (`pending`/`ready`/`failed`), pdf_key, pdf_sha256, pdf_pages, pdf_checks jsonb, render_error, rendered_at. Unique (draft_id, kind, number). |

Both have RLS and no delete for the app role. Templates are code (classic, modern, compact).
`applications` and its state machine come in Phase 5.

**As built in Phase 5** (migrations `0011` and `0012`, [ADR-0015](adr/0015-application-tracking.md), [ADR-0016](adr/0016-data-export-and-account-deletion.md)):

| Table | Key columns |
|---|---|
| `applications` | id, user_id, posting_id (composite FK, unique per user), status, close_reason (required exactly when `closed`), submitted_at, submitted_draft_id (composite FK), documents_used (`approved_draft`/`own`), evidence_document_id, submission_note, status_changed_at. The apply method and link are derived from the posting, not stored |
| `application_events` | id, user_id, application_id (composite FK), from_status, to_status, actor (`user`/`agent:builder`), reason, forced (a forced move needs a reason), created_at. Insert-only for the app role |
| `interviews` | id, user_id, application_id, scheduled_at, duration_minutes, kind, interviewers jsonb, location, notes, outcome (`pending`/`passed`/`failed`/`cancelled`) |
| `application_notes` | id, user_id, application_id, body |

All four have RLS. `applications` has no delete for the app role; `source_of_submission` is gone because submission is manual only.
`users.status` now allows `deleted`, and `purge_user(uuid)` (SECURITY DEFINER, current tenant only, only once marked deleted) deletes the LangGraph checkpoints and the user row, which cascades. Audit entries stay under the unlinked id.

### Contacts & outreach (P2)
| Table | Key columns |
|---|---|
| `contacts` | id, user_id, company_id, first_name, last_name, title, department, linkedin_url, relevance_score, confidence, role_kind, sources jsonb (`SourcedValue` per field), verified_at, retention_until |
| `contact_emails` | id, contact_id, user_id, email, kind (`personal_professional`/`generic`), verification_status (`public_verified`/`provider_verified`/`inferred_unverified`/`bounced`), source_url, provider, checked_at |
| `outreach_messages` | id, user_id, contact_id, application_id, channel, subject, body, status (`draft`/`approved`/`gmail_draft_created`/`sent`/`copied`/`failed`), external_id (gmail draft/message id), approval_request_id, sent_at |

**As built in Phase 6** (migration `0013`, [ADR-0017](adr/0017-gmail-and-outreach-drafts.md)): no `contacts` or `contact_emails` yet (Phase 8). The recipient lives on the message.

| Table | Key columns |
|---|---|
| `mail_connections` | id, user_id, provider (`gmail`, unique per user), status (`connected`/`expired`), account_email, scopes text[], token_ciphertext, wrapped_key, token_key_id (AES-256-GCM envelope; user id and provider bound as associated data), access_expires_at, connected_at, last_used_at, last_error. Replaces the planned `integrations` table |
| `outreach_messages` | id, user_id, application_id (composite FK), channel (`email`/`follow_up`/`linkedin_note`/`linkedin_message`), language, recipient_email, recipient_name, recipient_source (`posting`/`user`, set exactly when there is an address), linkedin_url, subject, body (≤ 20 000), attach_documents, status (`draft`/`awaiting_approval`/`sending`/`gmail_draft`/`sent`/`sent_manually`/`failed`; `sent_at` set exactly when sent), approval_id, external_id, copied_at, last_error |

Both have RLS. The export leaves the token columns out.

### Orchestration
| Table | Key columns |
|---|---|
| `workflow_runs` | id, user_id, workflow, status (`queued`/`running`/`waiting_user`/`succeeded`/`failed`/`cancelled`/`expired`), input jsonb, output jsonb, langgraph_thread_id, error jsonb, started_at, finished_at |
| `workflow_steps` | id, run_id, user_id, node, attempt, status, started_at, finished_at, error jsonb, usage jsonb |
| `outbox_events` | id, user_id, type, payload, created_at, published_at (feeds SSE/activity) |
| LangGraph checkpoint tables | managed by `langgraph-checkpoint-postgres` (separate schema `lg`) |
| procrastinate tables | managed (separate schema `queue`) |

## 4. Application status state machine (deterministic)

```mermaid
stateDiagram-v2
  [*] --> discovered
  discovered --> analyzed: match computed
  analyzed --> qualified: user shortlists / score ≥ user threshold
  analyzed --> closed: user dismisses
  qualified --> documents_generated: builder done
  documents_generated --> awaiting_user_validation
  awaiting_user_validation --> documents_generated: changes requested
  awaiting_user_validation --> ready_to_apply: user approves documents
  ready_to_apply --> submitted: user marks submitted / approved auto-submit succeeds
  ready_to_apply --> manual_action_required: automation stopped
  manual_action_required --> submitted: user completes manually
  submitted --> interview
  submitted --> rejected
  interview --> offer_received
  interview --> rejected
  offer_received --> closed
  rejected --> closed
```
Discovered/analyzed/qualified live on `user_jobs`. From `qualified` on, an `applications` row exists. A transition table in code (`ALLOWED_TRANSITIONS`) is the single source of truth. Users may force any transition with a reason (logged).

## 5. Memory layers mapping
| Layer | Storage | Write rules |
|---|---|---|
| User Profile Memory | `profiles`, `job_preferences`, `company_preferences`, `permission_policies` | user only (agents propose via suggestions) |
| Professional Knowledge Memory | fact tables + `knowledge_chunks` | provenance mixin; agents create `document_extracted`/`ai_inferred` rows or suggestions, never overwrite validated rows |
| Operational Workflow Memory | `workflow_*`, LangGraph checkpoints, `applications`, `generated_documents`, `approval_requests` | orchestrator + agents; retention-limited |

## 6. Retention & deletion
| Data | Default retention | Mechanism |
|---|---|---|
| Account & profile | until account deletion | delete cascade + object storage purge job |
| Dismissed `user_jobs` | 90 days | nightly job |
| Raw job HTML (`raw_storage_key`) | 30 days | lifecycle rule |
| Contacts unused | 180 days | `retention_until` sweep |
| Workflow checkpoints | 30 days after finish | sweep |
| LLM call metadata | 13 months (no prompt content stored by default) | partition drop |
| Audit log | 3 years, pseudonymised after account deletion | partition drop |
Account deletion: synchronous revocation of all integrations' tokens at the provider, then asynchronous hard delete within 30 days, with a confirmation email.
