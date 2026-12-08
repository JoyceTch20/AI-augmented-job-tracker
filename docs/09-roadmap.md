# 09 — Development Roadmap

> Each phase ends with: tests green in CI, docs updated, a demo of the user-visible outcome, and a short "completed / remaining / known issues" report. Durations assume one experienced developer working with Claude Code. They're indicative only.

```mermaid
gantt
  dateFormat  YYYY-MM-DD
  title CareerPilot phases (indicative)
  section MVP
  P0 Foundations             :p0, 2026-12-14, 10d
  Spikes S1–S4               :sp, after p0, 5d
  P1 Profile & knowledge     :p1, after sp, 12d
  P2 Job intake & discovery  :p2, after p1, 12d
  P3 Matching                :p3, after p2, 8d
  P4 Application builder     :p4, after p3, 15d
  P5 Tracking, approvals, dashboard :p5, after p4, 10d
  MVP hardening & beta       :p5b, after p5, 7d
  section Post-MVP
  P6 Gmail & outreach drafts :p6, after p5b, 10d
  P7 Assisted auto-apply     :p7, after p6, 15d
  P8 People intelligence     :p8, after p7, 10d
  P9 Scale & ops             :p9, after p8, 10d
```

## Phase 0: Foundations
**Goal:** a deployable skeleton with the security baseline and no features.
- Monorepo, `uv` + `pnpm` workspaces, pre-commit (ruff, mypy, eslint, prettier, gitleaks).
- Docker Compose: postgres (pgvector), minio, api, worker, web, latex-sandbox, clamav, mailpit.
- FastAPI app factory, settings, structlog, OTel, problem+json errors, health checks.
- SQLAlchemy + Alembic, RLS helper, `UserScope`, first migration (users, sessions, audit_log).
- Auth: register/login/logout, sessions, CSRF, Google OIDC.
- Governance skeleton: `AuthorizationService`, `ApprovalRequest`, audit writer (with tests).
- Queue (procrastinate) + LangGraph PostgresSaver wiring, `workflow_runs`, SSE endpoint.
- Next.js shell: auth pages, app layout, generated API client.
- CI: lint, type-check, unit + integration tests (Postgres service), cross-tenant suite, OpenAPI drift, image build + Trivy.
- ADRs 0001–0007 accepted.
**Exit:** two users can sign up, and the cross-tenant test passes; an approval round-trip works in a dummy workflow.

## Phase 1: Profile & professional knowledge (FR-01)
Built (see [phase-1 report](phases/phase-1-report.md)). Part A: facts, profile and preferences with provenance and history; documents with scan and text extraction; web pages. Part B: Claude extraction to grounded suggestions with consent and a per-user budget (ADR-0011), review UI, onboarding checklist. Embeddings moved to Phase 3 (ADR-0009). **Exit criterion still open:** extraction from a real CV with a real Claude call, which needs an API key.
- Profile/preferences/fact CRUD with provenance mixin and `fact_revisions`.
- Uploads (S3 port, ClamAV, type sniffing), document versions.
- CV text extraction (PDF/DOCX/TEX) → LLM structured extraction → `fact_suggestions` → review UI.
- Embeddings of facts into `knowledge_chunks`.
- Onboarding stepper.
**Exit:** upload a real CV, validate extracted facts, edit everything; provenance correct in DB.

## Phase 2: Job intake & discovery (FR-02)
Built (see [phase-2 report](phases/phase-2-report.md)):
- Greenhouse, Lever and Ashby boards; links (ATS API or JSON-LD, robots-aware, SSRF-safe); pasted text.
- Per-user postings with deduplication and closing.
- Manual and daily runs; a jobs page with decisions.

France Travail and Adzuna are deferred until credentials are available (ADR-0012).

**Exit criterion still open:** a daily run against real boards in a deployed environment. Tests
use recorded payloads on a fake web.
- `JobSourceConnector` protocol + `UserUrlConnector`, `FranceTravailConnector`, `GreenhouseConnector`, `LeverConnector`, `AshbyConnector`, `AdzunaConnector`.
- Quarantined extraction, normalisation, simhash dedup, sightings.
- Scheduler (daily per user) + manual run + rate limiting.
- Jobs feed UI.
**Exit:** daily discovery yields deduplicated postings with sources/timestamps; connector contract tests against recorded fixtures.

## Phase 3: Matching (FR-03)
**As built** ([ADR-0013](adr/0013-deterministic-matching.md), [report](phases/phase-3-report.md)):
deterministic requirement reading and a skill taxonomy instead of LLM extraction and
embeddings; the golden set of 20 pairs passes.
- Requirement extraction (cached, global), skill normalisation (embeddings + ESCO seed), scoring engine with presets, eligibility flags, explanation generation.
- Job detail page with breakdown.
**Exit:** golden set of 20 (profile, job) pairs with expected score bands and skill classifications passes.

## Phase 4: Application builder (FR-04, FR-08 partial)
**As built** ([ADR-0014](adr/0014-deterministic-application-builder.md), [report](phases/phase-4-report.md)):
- No LLM: the CV is selected and the letter filled from templates.
- A deterministic truth gate instead of an LLM judge.
- Tectonic runs in untrusted mode inside the worker; a separate sandbox service is deferred to
  Phase 9.
- The review UI is an Applications page, not a tab of an application (applications come in
  Phase 5).
- The golden set (117 cases, including the Kubernetes trap and 22 attacks) gives zero errors
  on generated output.
- `CvContent`/`LetterContent` models, 3 Jinja-LaTeX templates, escape filter (fuzz-tested).
- `prepare_application` LangGraph workflow with review interrupt.
- Quality gates `validate_cv`, `validate_letter` (deterministic + LLM judge).
- latex-sandbox service, PDF checks, versioning and diffs.
- Documents tab with bullet ↔ fact trace.
**Exit:** truthfulness golden set (including adversarial cases such as "job asks for Kubernetes, user has none") yields 0 unsupported claims in approved output.

## Phase 5: Tracking, approvals, dashboard (FR-09, FR-10, FR-05 MVP)
- State machine, events, interviews, notes, stats.
- Application Package + manual submission + evidence.
- Approvals inbox, activity timeline (SSE), dashboard, settings (permissions, integrations, automation, usage, privacy export/delete).
- E2E tests J1/J2.

> As built: see the [Phase 5 report](phases/phase-5-report.md). J1/J2 E2E tests are not written yet (no Playwright browser here).

**Exit = MVP:** you use it for your own job search for two weeks; issues triaged.

## Phase 6: Gmail & outreach drafts (FR-07 partial)
Gmail OAuth (testing mode), encrypted tokens, `email.create_draft`, per-message send approval, LinkedIn copy-text drafts, generic recruiting email from company site.

> As built: see the [Phase 6 report](phases/phase-6-report.md). Recipients come from the posting or from you; reading company sites for addresses moves to Phase 8.

## Phase 7: Assisted auto-apply (FR-05 P2)
Browser sandbox, Greenhouse/Lever/Ashby form adapters, hard stops, screenshot approvals, evidence capture.

## Phase 8: People intelligence (FR-06), **after legal review**
Per-user, capped, provenance-first contacts; optional email verification provider.

## Phase 9: Scale & operations
Redis if needed (measured), horizontal workers, backups/PITR, SLO dashboards, pentest, Google verification/CASA, public launch checklist.

## Definition of Done (every phase)
- [ ] Unit + integration tests written and passing; no skipped tests without a linked issue
- [ ] Cross-tenant + authorization suites passing
- [ ] Migrations reversible and reviewed
- [ ] OpenAPI exported, client regenerated
- [ ] Docs + ADRs updated
- [ ] Demo and phase report (done / remaining / known issues)
