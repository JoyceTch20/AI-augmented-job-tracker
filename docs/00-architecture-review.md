# 00 — Architecture Review: Challenges, Decisions and Open Questions

> Status: **Draft for review** · Date: 2026-12-07 · Read this file first.

This memo is the "critical engineering partner" part of the deliverable. It lists where I think the brief is risky, over-scoped or under-specified, what I recommend instead, and what I need from you before implementation starts. All other documents in `docs/` are written assuming the recommendations below are accepted. Each one marked **[ADR]** has a record in `docs/adr/`.

---

## 1. The ten challenges I'd raise

### C1. The MVP is too large. Cut it to a "prepare, don't act" platform
The brief describes seven agents, three of which (application submission, people intelligence, outreach) carry most of the **legal, ToS and reliability risk** and little of the core value. The core loop a job seeker actually repeats is:

> *profile → find jobs → see why a job fits → get a tailored CV + letter → track the application*

**Recommendation:** MVP = FR-01, FR-02 (restricted sources), FR-03, FR-04, FR-08 (the parts that apply), FR-09, FR-10 and the approval inbox. ApplicationAgent, PeopleIntelligenceAgent and OutreachAgent get their **contracts and permission model** in the MVP but are built in later phases. See `09-roadmap.md`.

### C2. LinkedIn, Indeed, APEC and WTTJ cannot be "searched" legitimately today
- **LinkedIn:** the User Agreement forbids scraping and automated access. There is no public Jobs Search API for individual developers; partner APIs need a commercial agreement. hiQ v. LinkedIn ended with LinkedIn winning on breach of contract.
- **Indeed:** the Publisher job search API is closed to new integrations.
- **APEC / Welcome to the Jungle:** no public job API. Their ToS restrict automated extraction.
- **France Travail:** has an **official API** ("Offres d'emploi v2" on francetravail.io, free, OAuth client credentials). ✅
- **Company career pages:** most use an ATS with a **public, documented job-board API**: Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Personio (XML feed). ✅ This is the best-quality, lowest-risk source, and it's underrated in the brief.
- **Aggregator APIs:** Adzuna (official API, covers France). ✅ Others possible later.

**Recommendation [ADR-0005]:** MVP connectors = `UserUrlConnector` (paste any job URL, fetched once on the user's behalf), `FranceTravailConnector`, `AtsBoardConnector` (Greenhouse/Lever/Ashby first), `AdzunaConnector`. LinkedIn/Indeed/APEC/WTTJ are supported **only through user-pasted URLs or user-forwarded job-alert emails** (Gmail read-only, later phase). We never crawl them. The connector interface keeps the door open if a partnership becomes possible.

### C3. People Intelligence is a GDPR problem before it's a technical problem
Collecting names, titles, LinkedIn URLs and inferred emails of recruiters is **processing personal data of third parties** (GDPR Art. 6 lawful basis, Art. 14 information duty, CNIL guidance on B2B prospecting). As the platform operator you become a controller (or joint controller with each user). Bulk discovery of employees from public pages is exactly what the CNIL has fined data brokers for.

**Recommendation:** build it last (Phase 8), and only after a short legal review. Design constraints now:
- Contacts are **per-user**, never pooled across users into a global "people database".
- Discovery is **on demand for one job/company**, capped (for example ≤ 5 contacts), never bulk.
- Sources limited to permitted APIs (company "team" pages, a contact-data provider with a DPA, user entry). No LinkedIn scraping.
- Automatic retention expiry (for example 6 months) for contacts not used.
- Inferred emails stored with `verification_status = inferred` and **never** shown without that label (already in the brief, good).

### C4. Automated form submission is brittle and should start as "assisted apply"
Every ATS form differs. Custom questions ("Why do you want to work here?", EEO surveys, salary fields, legal attestations) need judgement. Running headless Playwright **server-side with the user's credentials** is also a large security liability (credential storage, session hijack, IP reputation, ToS).

**Recommendation [ADR-0006]:**
1. MVP: an **Application Package**: tailored PDFs, field-by-field answers (copy buttons), the apply URL and a checklist. The user submits manually and clicks "Mark as submitted".
2. Phase 7: Playwright automation **only for ATS with public, unauthenticated application forms** (Greenhouse, Lever, Ashby) and only for fields mapped with high confidence. Hard stop on login, CAPTCHA, unknown required fields or anything that isn't on the allowlist. Submit only after an approval bound to a screenshot and payload hash.
3. Later: consider a **browser extension** that fills forms in the user's own browser session. It's legally and technically cleaner than server-side automation with stored credentials.

### C5. "Seven agents" should mostly be deterministic services
Most of the listed agent steps are plain business logic: dedup, scoring, status transitions, permission checks, PDF compilation. Making them LLM "agents" adds cost, latency and nondeterminism.

**Recommendation [ADR-0002]:** keep the seven **modules** with typed contracts, but treat each as a *service with a few LLM-powered steps*, not as an autonomous agent. LLMs are used for exactly:
- extracting structure from unstructured text (CV, job description),
- semantic skill normalisation (with embeddings first, LLM as fallback),
- writing (tailored bullets, letter, outreach text, explanations),
- fact-consistency judging (as a second check after deterministic checks).

LangGraph is used for the **long-running, interruptible workflows** (the application pipeline and outreach) where its checkpointing and `interrupt()` really help. Discovery is a scheduled job, matching is a function, and neither needs a graph.

### C6. Redis is unnecessary at MVP
Postgres can do everything Redis would do at MVP scale: job queue (`SELECT … FOR UPDATE SKIP LOCKED`), LangGraph checkpoints (`langgraph-checkpoint-postgres`), cache tables, rate-limit counters. One fewer stateful service means simpler ops, backups and local development.

**Recommendation [ADR-0003]:** MVP uses **Postgres only**, with `procrastinate` (Postgres-backed task queue) behind a `TaskQueuePort`. Redis gets added when there's a measured need: high-frequency rate limiting across many API replicas, pub/sub fan-out for SSE at scale, or hot caches. The port abstraction makes the swap local.

### C7. "Preserve the user's original CV design" conflicts with "structured JSON as source of truth"
Arbitrary user LaTeX can't be reliably round-tripped through JSON. It has custom macros, `\input`s and class files. And compiling untrusted LaTeX is a code-execution risk (`\write18`, `\openin`, file reads).

**Recommendation [ADR-0004]:**
- **Source of truth = structured `CvContent` (Pydantic)** derived from the professional knowledge base.
- **Templates = Jinja2 with LaTeX-safe delimiters** (`\VAR{}`, `\BLOCK{}`) plus a strict escaping filter. Ship 3–4 good templates.
- **"Preserve my design"** = a *template conversion* step: the user uploads their `.tex`, an LLM proposes a templated version (content replaced by placeholders), the user previews and accepts it, and it's stored as a private template. That's a one-time, human-validated conversion, not per-application LLM editing of raw LaTeX.
- Compilation: **Tectonic** in a sandboxed worker container. No network at compile time (package bundle pre-cached in the image), shell-escape disabled, read-only FS except a temp dir, CPU/time/memory limits.

### C8. "Never invent facts" needs a mechanism, not a prompt
Prompts alone can't guarantee this. **Recommendation:** the CV builder never generates free text from scratch. It **selects** facts by ID and may **rephrase** bullets. Every output bullet carries `source_fact_ids`. Validation is layered:
1. *Structural (deterministic):* companies, titles, dates, degrees, certifications and skill names must equal values in the knowledge base. Any number (%, €, counts) in a rewritten bullet must appear in its source fact.
2. *Semantic (LLM judge, separate call, no tools):* "Does bullet B make any claim not supported by facts F1..Fn?" Answers are structured, with a reason per claim.
3. *Human:* the diff view shows original fact vs rephrased bullet, and nothing leaves the platform without approval.

### C9. The approval model must be tamper-proof
"Explicit approval before sending" is only meaningful if what was approved is exactly what gets executed. **Recommendation:** an `ApprovalRequest` stores a canonical JSON payload plus its **SHA-256 hash**. The executor re-hashes the payload at execution time and refuses on mismatch. Approvals expire, are single-use and are tied to `user_id`. All external actions go through one `AuthorizationService.authorize(action, payload) → Allow | RequireApproval | Deny` (see `06-security.md`).

### C10. Gmail "create drafts" needs a restricted scope that requires Google verification
`gmail.compose` (needed for drafts) is a **restricted** scope. For a public multi-user app, Google requires OAuth app verification **and an annual third-party security assessment (CASA)**. In "Testing" mode you're limited to 100 named test users.

**Recommendation:** fine for MVP/beta (testing mode, you plus a few testers). Budget for the CASA assessment before a public launch, or fall back to `mailto:` links / `.eml` download / copy-paste, which need no scope at all. The `EmailProviderPort` makes this a configuration choice.

---

## 2. Other technical recommendations (smaller)

| Topic | Recommendation | Why |
|---|---|---|
| Multi-tenancy | App-level `user_id` scoping **plus** Postgres Row-Level Security as defence in depth **[ADR-0007]** | A forgotten `WHERE` clause can't leak data |
| Job postings | **Global** canonical `job_postings` table (public data, shared) + **per-user** `user_jobs` | Dedup and extraction cost paid once; personal data stays per-user |
| Auth | Backend-owned auth (FastAPI): argon2id passwords + "Sign in with Google", **httpOnly session cookies**, CSRF token. Next.js acts as a thin BFF | Avoids storing JWTs in the browser and splitting auth across two stacks |
| LLM provider | `LLMPort` with structured-output support; default Anthropic Claude (Sonnet-tier for writing/judging, Haiku-tier for extraction/classification), configurable per task | Cost control; replaceable |
| Prompt injection | "Quarantined extractor" pattern: untrusted text is only processed by LLM calls that **have no tools** and must return a schema; downstream steps only see the validated schema | Injection in a job description can't trigger tools |
| Frontend ↔ API types | OpenAPI → generated TS client (`openapi-typescript` + `openapi-fetch`) | One source of truth for contracts |
| Component library | shadcn/ui (Radix + Tailwind) | Owned code, accessible, no lock-in |
| Python tooling | `uv`, `ruff`, `mypy --strict` on domain/app layers, `pytest`, Alembic | Fast and standard |
| Observability | `structlog` JSON logs with `request_id`/`run_id`/`user_id`, OpenTelemetry traces, `llm_calls` table for cost | "What did the agent do and what did it cost?" must be answerable |
| Embeddings | pgvector in the main Postgres; embedding model behind `EmbeddingPort`; store `model` + `dim` per row | Model swaps need re-embedding; keep it explicit |

---

## 3. Missing specifications: questions for you

Defaults that I'll use if you don't answer are in *italics*.

1. **Market & language.** France-only at first? Are CVs and letters in French, English or both? *France first; FR + EN documents.*
2. **Users at launch.** Just you, a closed beta (< 100) or public? This drives Gmail verification, hosting and GDPR work. *You + closed beta.*
3. **Hosting target.** A single VPS with Docker Compose, or a cloud PaaS? *Single VPS / Compose for MVP, with images ready for any container platform.*
4. **LLM provider & budget.** Is Anthropic Claude acceptable as default? Monthly budget per user? *Claude; a per-user monthly token budget enforced by the platform.*
5. **Discovery cadence.** How often should discovery run per user? *Daily plus on demand.*
6. **CV templates.** Do you have an existing LaTeX CV you want as the first converted template? *Please share it; it becomes the reference test fixture.*
7. **Matching weights.** Should users be able to edit weights in the UI, or only choose presets ("skills-first", "location-first")? *Presets in MVP, raw weights in advanced settings later.*
8. **Data retention.** Default retention for discovered-but-ignored jobs, generated documents and contacts? *Jobs 90 days, unused contacts 180 days, documents until the user deletes them.*
9. **Admin role.** Do you need an operator/admin UI (user management, usage), or just a CLI? *CLI + read-only admin metrics in MVP.*
10. **Legal entity.** Will this be operated by a company (needed for Google verification, DPAs, privacy policy)? *Assumed yes before public launch; not needed for the beta.*

---

## 4. Decisions I need from you to start Phase 0

- [ ] Accept the reduced MVP scope (C1) and source list (C2).
- [ ] Accept "assisted apply" before automation (C4).
- [ ] Accept Postgres-only at MVP (C6).
- [ ] Accept structured-content + template conversion for CVs (C7).
- [ ] Answer questions 1–4 in §3 (the others can wait).

## 5. Document map

| # | Document |
|---|---|
| 01 | [Product requirements](01-prd.md) |
| 02 | [System architecture](02-system-architecture.md) |
| 03 | [Agents: responsibilities, contracts, interactions](03-agents.md) |
| 04 | [Data model (ERD)](04-data-model.md) |
| 05 | [API architecture](05-api.md) |
| 06 | [Security & permissions](06-security.md) |
| 07 | [Frontend pages & user journeys](07-frontend.md) |
| 08 | [Technical risk assessment](08-risks.md) |
| 09 | [Development roadmap](09-roadmap.md) |
| 10 | [Repository structure](10-repo-structure.md) |
| ADR | [Architecture decision records](adr/) |
