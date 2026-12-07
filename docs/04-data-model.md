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
| Table | Key columns |
|---|---|
| `profiles` | user_id (PK), first_name, last_name, phone, email_public, linkedin_url, city, country, mobility jsonb, headline, summary, work_authorization jsonb |
| `job_preferences` | user_id, target_titles text[], industries text[], contract_types enum[], salary_min, salary_currency, salary_period, locations jsonb (geo + radius), remote_policy enum, seniority enum[], objectives text, scoring_preset |
| `company_preferences` | id, user_id, company_name, company_id (nullable), kind (`preferred`/`excluded`) |
| `experiences` | id, user_id, company, title, employment_type, location, start_ym, end_ym, description, **provenance mixin** |
| `achievements` | id, experience_id, user_id, text, metrics jsonb, **provenance mixin** |
| `educations` | id, user_id, institution, degree, field, start_ym, end_ym, grade, **provenance** |
| `projects` | id, user_id, name, context (`academic`/`personal`/`professional`), description, url, start_ym, end_ym, **provenance** |
| `skills` | id, canonical_name, kind (`technical`/`soft`/`tool`/`domain`), aliases text[], esco_uri (nullable) (**global**) |
| `user_skills` | id, user_id, skill_id, proficiency (1–5), years, last_used_ym, **provenance** |
| `skill_evidence` | id, user_skill_id, user_id, evidence_type (`experience`/`achievement`/`project`/`certification`/`document`), evidence_id |
| `certifications` | id, user_id, name, issuer, issued_ym, expires_ym, credential_url, document_id, **provenance** |
| `languages` | id, user_id, language (ISO 639-1), level (CEFR), **provenance** |
| `fact_suggestions` | id, user_id, target_table, target_id (nullable = new), proposed jsonb, reason, source_document_id, status (`pending`/`accepted`/`rejected`) |
| `fact_revisions` | append-only change history (see conventions) |
| `knowledge_chunks` | id, user_id, entity_type, entity_id, content, embedding `vector(1024)`, embedding_model, content_sha256. Index: HNSW `vector_cosine_ops` |

### Documents
| Table | Key columns |
|---|---|
| `documents` | id, user_id, kind (`cv_upload`/`latex_source`/`certificate`/`generated_pdf`/`evidence`/`other`), title, current_version_id, retention_until |
| `document_versions` | id, document_id, user_id, version_no, storage_key, mime_type, size_bytes, sha256, scan_status (`pending`/`clean`/`infected`), extracted_text_key, created_by (user/agent) |

### Jobs & matching (global vs per-user)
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

### Contacts & outreach (P2)
| Table | Key columns |
|---|---|
| `contacts` | id, user_id, company_id, first_name, last_name, title, department, linkedin_url, relevance_score, confidence, role_kind, sources jsonb (`SourcedValue` per field), verified_at, retention_until |
| `contact_emails` | id, contact_id, user_id, email, kind (`personal_professional`/`generic`), verification_status (`public_verified`/`provider_verified`/`inferred_unverified`/`bounced`), source_url, provider, checked_at |
| `outreach_messages` | id, user_id, contact_id, application_id, channel, subject, body, status (`draft`/`approved`/`gmail_draft_created`/`sent`/`copied`/`failed`), external_id (gmail draft/message id), approval_request_id, sent_at |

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
