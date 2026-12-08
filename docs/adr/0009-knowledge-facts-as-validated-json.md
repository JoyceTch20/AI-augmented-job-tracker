# ADR-0009: Professional facts in one table, validated per kind
**Status:** Accepted · **Date:** 2026-12-07

## Context
04-data-model planned one table per kind of fact (experiences, achievements, educations, projects, user_skills, certifications, languages), each with a provenance mixin, plus a global `skills` table, `skill_evidence` and `company_preferences`.

The rules that matter are the same for every kind:
- provenance, and who may change what (agents never overwrite what the user entered or confirmed);
- an append-only edit history;
- suggestions the user accepts or rejects;
- tenant isolation.

Seven tables would mean writing and testing those rules seven times. Suggestions and revisions would also need a polymorphic `target_table` reference that the database cannot check.

## Decision
- **One `facts` table**: `kind`, `data jsonb`, the provenance columns (`provenance`, `source_document_id`, `source_span`, `confidence`, `validated_at`), and `parent_id` for achievements.
  - Each kind's fields are a Pydantic model in the domain (`FIELDS[kind]`). Every write goes through `parse_fields`, which rejects unknown fields and invalid formats such as dates, URLs and ISO codes.
  - The API exposes typed per-kind routes and schemas, so the contract stays precise.
- **The database still enforces what it can:**
  - `kind` check;
  - an achievement must have a parent, which must be the experience named in its data (`ck_facts_parent`);
  - a composite parent key `(parent_id, user_id)`, so a fact cannot hang off another user's fact;
  - `validated_at` is set exactly when provenance is `user_validated`;
  - uniqueness of a user's skill names (case-insensitive) and languages.
- **Profile and preferences** are one validated JSON row per user (`profiles`, `job_preferences`), with history in the same `fact_revisions` log.
- **Revisions** (`fact_revisions`) are append-only at the privilege level: the application role has SELECT and INSERT only. A save that changes nothing leaves no revision.
- **Provenance rules live in the domain:**
  - agents (`agent:<name>`) can propose suggestions, or update facts that are still machine-made; `user_provided` and `user_validated` facts refuse them (`FACT_PROTECTED`);
  - a user's edit of a machine-made fact makes it `user_validated`;
  - accepting a suggestion produces a `user_validated` fact that keeps the source quote and confidence.

## Alternatives
- **Table per kind (the original plan).** Stronger column typing in SQL, at the cost of seven copies of the provenance, history and suggestion logic. The column typing buys little: no query needs to join on fields inside a fact yet. Revisit for a kind whose fields need SQL-level querying; extracting it into its own table is a contained migration.
- **EAV (one row per field).** Rejected: no validation, painful reads.

## Consequences
- Validation is only as good as the domain models, so they are unit-tested per kind (dates in order, URL schemes, ISO codes, unknown fields).
- Not built yet, and planned:
  - Skills are user-scoped names, not linked to a global skills table. Normalisation (aliases, ESCO) comes with matching in Phase 3.
  - `skill_evidence` and the separate `company_preferences` table are deferred. Preferred and excluded companies are lists in the preferences row.
  - Embeddings (`knowledge_chunks`) move to Phase 3, where matching is their first consumer.
