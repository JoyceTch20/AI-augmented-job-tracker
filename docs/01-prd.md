# 01 — Product Requirements Document (PRD)

> Status: Draft · Owner: Product/Tech lead · Depends on: `00-architecture-review.md`

## 1. Problem
Job seekers spend most of their time on repetitive, low-leverage work: scanning boards, judging fit, rewriting the same CV, copy-pasting into forms and tracking it all in spreadsheets. Existing tools either automate recklessly (mass-apply bots that get accounts banned and produce untruthful CVs) or don't automate at all.

## 2. Vision
CareerPilot is a **trustworthy co-pilot**. It does the tedious work, explains its reasoning and **never acts externally without the user's explicit approval**. Truthfulness of application documents is a hard product guarantee, not just a feature.

## 3. Personas
| Persona | Description | Primary need |
|---|---|---|
| **Active seeker** (primary) | Engineer/professional in France, applying to 10–40 jobs/month | Save time and tailor quality |
| **Passive seeker** | Employed, watches for exceptional opportunities | Precise alerts and low noise |
| **Career switcher** | Transferable skills, non-linear profile | Explainable matching that doesn't auto-reject |
| **Operator/Admin** (internal) | Runs the platform | Usage, cost, abuse monitoring |

## 4. Product principles
1. **User in control.** Every external action (submit, send, post) needs explicit, specific approval.
2. **Truth by construction.** Generated documents only contain facts from the user's validated knowledge base.
3. **Explain everything.** Scores, selections and agent actions are traceable to inputs.
4. **Legitimate access only.** Official APIs and permitted access. No bypassing of protections.
5. **Data minimisation.** Collect what's needed, isolate per user, delete on request.

## 5. Scope: MVP vs Future

Legend: **MVP** = required for first release · **P2** = next release · **Future** = backlog.

### FR-01 Onboarding & profile
| ID | Requirement | Scope |
|---|---|---|
| FR-01.1 | Multi-step onboarding (identity → contact → CV upload → review extracted facts → preferences → integrations → automation settings) with save-and-resume | MVP |
| FR-01.2 | Profile entities: identity, contact, LinkedIn URL, location/mobility, title/summary, education, experiences (+ achievements), projects, skills (+ proficiency, evidence links), certifications, languages | MVP |
| FR-01.3 | Preferences: objectives, industries, titles, preferred/excluded companies, contracts, salary, geography, remote | MVP |
| FR-01.4 | Upload CV (PDF/DOCX/LaTeX), certificates, other docs; virus scan and type validation | MVP |
| FR-01.5 | AI extraction of facts from CV with provenance = `document_extracted`; user reviews → `user_validated` | MVP |
| FR-01.6 | All data editable; edit history retained | MVP |
| FR-01.7 | Import LinkedIn data via the user's official LinkedIn data export (ZIP) | P2 |

### FR-02 Job discovery
| ID | Requirement | Scope |
|---|---|---|
| FR-02.1 | Connector interface; one connector per source | MVP |
| FR-02.2 | Sources: user URL, France Travail API, ATS boards (Greenhouse, Lever, Ashby), Adzuna | MVP |
| FR-02.3 | Query generation from preferences (deterministic templates + optional LLM expansion) | MVP |
| FR-02.4 | Structured extraction and normalisation (title, company, location, contract, salary, remote, seniority, requirements, responsibilities) | MVP |
| FR-02.5 | Deduplication (exact URL/ID + fuzzy content fingerprint) | MVP |
| FR-02.6 | Source URL and collection timestamp per sighting | MVP |
| FR-02.7 | Scheduled discovery (daily) plus manual trigger | MVP |
| FR-02.8 | Job alert ingestion from Gmail (read-only label) for LinkedIn/Indeed/WTTJ alerts | P2 |
| FR-02.9 | More ATS (Workable, SmartRecruiters, Recruitee, Personio) | P2 |
| — | LinkedIn/Indeed/APEC/WTTJ crawling | **Out of scope** (ToS) |

### FR-03 Matching
| ID | Requirement | Scope |
|---|---|---|
| FR-03.1 | Deterministic weighted score (0–100) over dimensions: skills, experience, education, projects, responsibilities, industry, seniority, location, contract, preferences | MVP |
| FR-03.2 | Output: score, per-dimension sub-scores, matching/missing/transferable skills, strengths, weaknesses, eligibility constraints (e.g. work permit, language, mandatory degree), explanation | MVP |
| FR-03.3 | Weight presets; configuration versioned | MVP |
| FR-03.4 | UI wording: "compatibility score", never "chance of being hired" | MVP |
| FR-03.5 | No automatic rejection: low-scoring jobs are ranked lower and stay visible | MVP |
| FR-03.6 | User feedback ("good fit / bad fit") to tune presets | P2 |

### FR-04 Application builder
| ID | Requirement | Scope |
|---|---|---|
| FR-04.1 | Tailored CV built from `CvContent` (Pydantic), selected facts, Jinja-LaTeX template | MVP |
| FR-04.2 | Motivation letter / application text (FR or EN) | MVP |
| FR-04.3 | Layered factual-consistency validation (deterministic + LLM judge) with report | MVP |
| FR-04.4 | Tectonic compile in sandbox; PDF checks (page count, fonts embedded, text extractable, no overflow, no leftover placeholders) | MVP |
| FR-04.5 | Version history for each generated document; diff vs. previous version | MVP |
| FR-04.6 | User template conversion ("preserve my design") | P2 |
| FR-04.7 | DOCX output | Future |

### FR-05 Application agent
| ID | Requirement | Scope |
|---|---|---|
| FR-05.1 | Detect application method (ATS type, email, external form, unknown) | MVP |
| FR-05.2 | Application Package: PDFs, prepared answers, checklist, apply link, manual instructions | MVP |
| FR-05.3 | Manual "mark as submitted" with optional evidence (screenshot/confirmation email) | MVP |
| FR-05.4 | Playwright form filling for allowlisted public ATS forms; stop on auth/CAPTCHA/unknown required fields; approval with screenshot before submit; evidence capture | P2 |
| FR-05.5 | Browser-extension assisted fill | Future |

### FR-06 People intelligence: **P2/Future, after legal review** (see review C3)
Contract and data model defined in MVP; implementation later. Per-user contacts only, on demand, capped, with provenance and verified/inferred distinction.

### FR-07 Outreach
| ID | Requirement | Scope |
|---|---|---|
| FR-07.1 | Draft LinkedIn connection notes / messages / follow-ups as **copyable text + profile link** (no LinkedIn automation, ever) | P2 |
| FR-07.2 | Personalised emails; generic recruiting addresses (e.g. jobs@ from company site) | P2 |
| FR-07.3 | Gmail OAuth; create drafts by default; send only with per-message approval | P2 |
| FR-07.4 | Inferred email patterns labelled "unverified hypothesis"; optional verification provider | Future |

### FR-08 Quality & compliance
| ID | Requirement | Scope |
|---|---|---|
| FR-08.1 | Validation gates callable by every workflow: job consistency, CV facts, letter consistency, duplicate application, permission check | MVP |
| FR-08.2 | Contact provenance checks | P2 |
| FR-08.3 | Untrusted-content handling (quarantined extraction, output schemas, tool allowlists) | MVP |

### FR-09 Tracking
| ID | Requirement | Scope |
|---|---|---|
| FR-09.1 | Status state machine (Discovered → … → Closed) with allowed transitions | MVP |
| FR-09.2 | Comments, manual status edits, interview records (date, type, people, notes) | MVP |
| FR-09.3 | Filters/search; statistics (funnel, response rate, time-in-stage) | MVP (basic) / P2 (advanced) |

### FR-10 Dashboard
Overview, scores, pipeline (kanban), documents, pending approvals, agent activity, integration status, automation settings: **MVP**. Contacts and outreach panels: **P2**.

## 6. Non-functional requirements
| Category | Target (MVP) |
|---|---|
| Availability | 99% (single region, best effort) |
| Latency | API p95 < 300 ms (non-LLM); match of 1 job < 10 s; CV generation < 60 s |
| Scale | 1 000 users, 200 jobs/user/day discovered, 50 tailored docs/user/month |
| Cost | LLM cost tracked per user; configurable monthly cap |
| Security | OWASP ASVS L2 as target; encryption at rest for tokens/documents; audit log for all external actions |
| Privacy | GDPR: export, deletion, retention, records of processing |
| Accessibility | WCAG 2.2 AA |
| i18n | UI FR + EN |
| Observability | Structured logs, traces, per-run cost |

## 7. Success metrics
- Time from "job discovered" to "application package ready" < 5 min of user time.
- ≥ 90% of generated CV bullets accepted without edit; **0** unsupported factual claims reaching an approved document (audited sample).
- Weekly active usage of the pipeline view; % of jobs with a recorded outcome.

## 8. Out of scope (explicitly)
Mass auto-apply; LinkedIn automation of any kind; CAPTCHA solving; credential storage for third-party job sites (until a dedicated decision); recruiting-side features.
