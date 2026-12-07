# 08 — Technical Risk Assessment

> Scale: Likelihood (L) and Impact (I) 1–5 · Score = L×I · 🔴 ≥ 15 · 🟠 8–14 · 🟢 ≤ 7

| # | Risk | L | I | Score | Mitigation | Owner phase |
|---|---|---|---|---|---|---|
| R1 | **Source access/ToS**: major boards (LinkedIn, Indeed, APEC, WTTJ) have no permitted API, which limits discovery coverage | 5 | 4 | 🔴 20 | Official APIs + ATS boards + user URLs + (P2) job-alert email ingestion; communicate coverage honestly; track coverage metric | 2 |
| R2 | **Hallucinated CV/letter content** reaches a recruiter | 3 | 5 | 🔴 15 | Selection-by-ID, deterministic field copying, number tracing, LLM judge, mandatory human review, audit sampling, golden test set | 4 |
| R3 | **GDPR exposure** from people intelligence and contact emails | 4 | 4 | 🔴 16 | Defer to P2 after legal review; per-user scope; caps; retention; provenance; DPAs | 8 |
| R4 | **Prompt injection** via job posts/pages/emails triggers unwanted behaviour | 3 | 4 | 🟠 12 | Quarantined extraction, no tools on untrusted input, actions gated by deterministic AuthorizationService, red-team test corpus | 0–4 |
| R5 | **Cross-tenant data leak** | 2 | 5 | 🟠 10 | RLS + scoped repositories + cross-tenant test suite as required CI check | 0 |
| R6 | **Gmail restricted-scope verification** (CASA) blocks public launch of drafts/sending | 4 | 3 | 🟠 12 | Testing mode for beta; fallbacks (mailto, .eml, copy); budget verification before launch | 6 |
| R7 | **Form automation brittleness** (ATS DOM changes, custom questions) | 5 | 3 | 🔴 15 | Assisted apply first; allowlisted ATS only; contract tests with recorded pages; graceful fallback to manual | 7 |
| R8 | **LLM cost overrun** | 3 | 3 | 🟠 9 | Shared extraction cache across users, Haiku-tier for extraction, budgets per user, cost dashboard, call-count targets | 1+ |
| R9 | **LLM structured-output failures** (invalid JSON, schema drift) | 3 | 2 | 🟢 6 | Provider-native structured outputs/tool schemas, Pydantic validation, bounded repair retry, fallback status `needs_review` | 1+ |
| R10 | **LaTeX compile issues** (missing packages, overflow, fonts, untrusted templates) | 4 | 3 | 🟠 12 | Pre-cached Tectonic bundle, curated templates, overflow detection + shortening loop, sandbox | 4 |
| R11 | **User LaTeX template conversion** quality ("preserve my design") | 4 | 2 | 🟠 8 | P2 feature, human-validated conversion, fallback to closest system template | 5 |
| R12 | **Matching perceived as wrong/unfair** (career switchers, FR/EN skill naming) | 3 | 3 | 🟠 9 | Explainable breakdown, transferable skills, multilingual embeddings, ESCO skill taxonomy, user feedback loop, no auto-reject | 3 |
| R13 | **LangGraph API churn / lock-in** | 3 | 2 | 🟢 6 | Graph code confined to `orchestration`; nodes call plain use cases; pinned versions; ADR allows a later Temporal migration | 4 |
| R14 | **Scope creep / solo-developer bandwidth** | 4 | 4 | 🔴 16 | Strict MVP cut, phase gates, each phase shippable | all |
| R15 | **Dedup errors** (same job reposted, or different jobs merged) | 3 | 2 | 🟢 6 | Conservative merge (same company required), user "not a duplicate" action, metrics | 2 |
| R16 | **Account bans for users** if automation looks abusive | 2 | 4 | 🟠 8 | No LinkedIn automation, human-paced actions, per-day caps, never run with users' third-party credentials | 7 |
| R17 | **Job posting staleness** (closed jobs) | 4 | 2 | 🟠 8 | Re-check `open` status via source before preparing; `expires_at`; periodic recheck of shortlisted jobs | 2 |

## Top 5 to watch
1. R1 coverage: validate early (Phase 2 spike) how many relevant jobs official sources + ATS boards actually yield for *your* target profile. **This is the product's biggest value risk.**
2. R2 truthfulness: build the golden test set before the builder.
3. R14 scope: hold the MVP line.
4. R7 automation: don't start before MVP usage proves the value.
5. R3 GDPR: legal input before Phase 8.

## Spikes recommended before committing (time-boxed)
| Spike | Question | Time-box |
|---|---|---|
| S1 | France Travail + Adzuna + ATS board yield for 3 sample profiles | 2 days |
| S2 | Claude structured extraction accuracy on 30 real FR/EN job posts and 10 CVs | 2 days |
| S3 | Tectonic in a no-network container with 3 templates, compile time + overflow detection | 1 day |
| S4 | LangGraph interrupt/resume with PostgresSaver across worker restarts | 1 day |
