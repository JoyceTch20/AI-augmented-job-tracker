# 03 — Agents: Responsibilities, Contracts and Interactions

> Status: Draft · Related: ADR-0002 (agents as services), ADR-0006 (assisted apply)

## 1. What "agent" means in CareerPilot
An **agent** is a module with:
- one responsibility,
- typed `Input` / `Output` Pydantic models (versioned: `schema_version`),
- an explicit **tool allowlist** enforced at runtime (not just by prompt),
- deterministic steps by default and LLM steps only where semantics or language generation are needed,
- structured error results (`AgentError` with `code`, `retryable`, `user_action_required`),
- logging with `run_id` and cost accounting,
- unit tests (deterministic logic, LLM mocked with recorded fixtures) and integration tests (real DB, fake connectors).

Agents **never call each other directly**. The **Orchestrator** composes them, passing only typed outputs. No free-form text crosses an agent boundary, except as a typed field such as `explanation: str` that's meant for display.

```mermaid
flowchart TB
  O{{Orchestrator<br/>LangGraph + task queue}}
  Q[[QualityComplianceAgent<br/>validation gates]]
  AZ[[AuthorizationService<br/>governance]]
  O --> JD[JobDiscoveryAgent]
  O --> JM[JobMatchingAgent]
  O --> AB[ApplicationBuilderAgent]
  O --> AA[ApplicationAgent]
  O --> PI[PeopleIntelligenceAgent · P2]
  O --> OA[OutreachAgent · P2]
  JD -. gate .-> Q
  AB -. gate .-> Q
  AA -. gate .-> Q
  PI -. gate .-> Q
  OA -. gate .-> Q
  AA ==> AZ
  OA ==> AZ
  JD ==> AZ
  PI ==> AZ
```

## 2. Common contract types

```python
# shared/contracts.py (illustrative)
class Provenance(StrEnum):
    USER_PROVIDED = "user_provided"
    DOCUMENT_EXTRACTED = "document_extracted"
    AI_INFERRED = "ai_inferred"
    USER_VALIDATED = "user_validated"
    EXTERNAL_PUBLIC = "external_public"   # e.g. a job posting, a company page

class AgentContext(BaseModel):
    user_id: UUID
    run_id: UUID
    locale: Literal["fr", "en"]
    budget: LlmBudget          # remaining tokens/cost for this run
    deadline: datetime

class AgentError(BaseModel):
    code: str                   # e.g. "SOURCE_RATE_LIMITED", "CAPTCHA_DETECTED"
    message: str
    retryable: bool
    user_action_required: bool

class AgentResult[T](BaseModel):
    ok: bool
    output: T | None
    errors: list[AgentError] = []
    warnings: list[str] = []
    usage: UsageSummary         # llm calls, tokens, cost, duration
```

## 3. Agents

### 3.1 JobDiscoveryAgent
**Responsibility:** turn user preferences into normalised, de-duplicated job postings.

| | |
|---|---|
| Input | `DiscoveryInput { user_id, sources: list[SourceId] \| None, since: datetime \| None, max_results_per_source: int, manual_urls: list[HttpUrl] }` |
| Output | `DiscoveryResult { new_postings: list[PostingRef], updated: list[PostingRef], duplicates: int, per_source: list[SourceRunStats] }` |
| LLM steps | (a) optional query expansion (synonyms of titles, FR/EN), cached per preference hash; (b) structured extraction of unstructured descriptions (**quarantined**: no tools, schema output) |
| Deterministic | query templates, connector calls, normalisation (contract enums, location geocoding, salary parsing), fingerprinting, dedup, persistence |
| Tools allowed | `JobSourceConnector.search/fetch` (via AuthorizationService `read:job_source`), `LLMPort.extract`, `JobRepository` |
| Errors | `SOURCE_UNAVAILABLE` (retryable), `SOURCE_RATE_LIMITED` (retryable, backoff), `SOURCE_FORBIDDEN` (non-retryable → connector disabled + alert), `EXTRACTION_INVALID` (posting stored as `needs_review`) |

**Connector interface**
```python
class JobSourceConnector(Protocol):
    id: SourceId
    capabilities: ConnectorCapabilities   # search, fetch_by_url, incremental, rate_limit
    async def search(self, q: JobQuery, cursor: str | None) -> SearchPage[RawJob]: ...
    async def fetch(self, url_or_id: str) -> RawJob: ...
    def can_handle_url(self, url: HttpUrl) -> bool: ...
```
**Dedup:** (1) exact `(source, external_id)`; (2) canonical URL; (3) `simhash` of normalised description + company + title, with candidates within Hamming distance ≤ 3 and same company merged into one `job_posting` with multiple `job_sightings`.

### 3.2 JobMatchingAgent
**Responsibility:** explainable compatibility between one user profile snapshot and one posting.

> **As built in Phase 3** ([ADR-0013](adr/0013-deterministic-matching.md)): matching is fully
> deterministic and calls no model. Skills use a curated taxonomy (aliases, families,
> implications) instead of embeddings; requirements are read by rules; the candidate is built
> from confirmed facts only; the explanation is assembled from the breakdown. Skill
> `importance` is `required` or `preferred`, skills are one list with a `status`, and there is
> no `similarity` field. The design below is kept as the target for an optional LLM pass.

| | |
|---|---|
| Input | `MatchInput { user_id, posting_id, scoring_config_id }` |
| Output | `MatchResult` (below) |
| LLM steps | (a) requirement extraction from posting (once per posting, cached, shared across users); (b) skill normalisation fallback when embedding similarity is ambiguous; (c) natural-language explanation **generated from the computed breakdown**, not the other way round |
| Deterministic | sub-scores, weighting, eligibility checks, final score |

```python
class SkillMatch(BaseModel):
    requirement: str
    importance: Literal["required", "preferred", "nice_to_have"]
    status: Literal["matched", "transferable", "missing"]
    evidence_fact_ids: list[UUID]      # where the user demonstrates it
    similarity: float                  # 0..1

class MatchResult(BaseModel):
    score: int                         # 0..100, "compatibility", not probability
    sub_scores: dict[Dimension, DimensionScore]   # value, weight, rationale
    matching_skills: list[SkillMatch]
    missing_skills: list[SkillMatch]
    transferable_skills: list[SkillMatch]
    strengths: list[str]
    weaknesses: list[str]
    eligibility: list[EligibilityFlag] # e.g. WORK_PERMIT_UNKNOWN, LANGUAGE_REQUIRED_C1
    explanation: str
    profile_snapshot_hash: str
    scoring_config_version: int
```
**Scoring:** `score = Σ wᵢ·sᵢ / Σ wᵢ` across dimensions with available data. Missing data **lowers confidence, not score**: a `confidence` field is reported separately. Skill similarity uses embeddings between requirement and user skill/evidence chunks. Thresholds: ≥ 0.82 matched, 0.65–0.82 transferable (the LLM confirms), otherwise missing. Eligibility flags never zero the score. They're displayed.

### 3.3 ApplicationBuilderAgent
**Responsibility:** produce truthful, tailored CV and letter as versioned PDFs.

> **As built in Phase 4** ([ADR-0014](adr/0014-deterministic-application-builder.md)):
> - **No LLM step.** The CV is a ranked selection of confirmed facts, copied verbatim. The
>   letter is filled from fixed English and French templates.
> - **Every `Line` carries `sources`, `kind` (claim or courtesy) and `origin` (generated or
>   edited).** The truth gate checks each claim against that line's own sources: an error for
>   generated text, a warning to acknowledge for your edits.
> - **Approval echoes the content hashes.** The review is the `prepare_application`
>   interrupt.
> - The models below are the original design; the shipped ones are in
>   `builder/domain/content.py`.

| | |
|---|---|
| Input | `BuildInput { user_id, posting_id, match_result_id, template_id, language, options: { max_pages, tone, letter_kind } }` |
| Output | `BuildResult { cv: GeneratedDocRef, letter: GeneratedDocRef, validation: ValidationReport, pdf_checks: PdfCheckReport }` |
| LLM steps | fact ranking (assist only, combined with deterministic relevance from matching evidence), bullet rephrasing, summary line, letter writing, LLM fact-judge |
| Deterministic | fact retrieval, selection limits, `CvContent` assembly, escaping, template rendering, Tectonic compile, PDF checks, versioning |
| Tools allowed | `KnowledgeRepository.read`, `LLMPort`, `DocumentCompilerPort`, `ObjectStoragePort.write`, `QualityGate.validate_cv/letter` |

```python
class CvBullet(BaseModel):
    text: str
    source_fact_ids: list[UUID] = Field(min_length=1)    # no orphan bullets
    rephrased: bool

class CvExperience(BaseModel):
    experience_id: UUID           # copied fields below MUST equal DB values
    company: str
    title: str
    start: YearMonth
    end: YearMonth | None
    location: str | None
    bullets: list[CvBullet]

class CvContent(BaseModel):
    schema_version: Literal[1]
    identity: CvIdentity
    headline: str
    summary: CvBullet | None
    experiences: list[CvExperience]
    education: list[CvEducation]
    projects: list[CvProject]
    skills: list[CvSkillGroup]    # each skill references a user_skill_id
    certifications: list[CvCertification]
    languages: list[CvLanguage]
```

### 3.4 ApplicationAgent
**MVP: Application Package.** **P2: allowlisted automation.**

| | |
|---|---|
| Input | `ApplyInput { user_id, application_id, mode: Literal["package","assisted_auto"] }` |
| Output | `ApplyResult { method: ApplicationMethod, package: ApplicationPackage, automation: AutomationReport \| None, status: Literal["ready_for_manual","awaiting_approval","submitted","manual_action_required","failed"] }` |
| Detection | URL/ATS fingerprinting (deterministic: hostnames, DOM markers like `boards.greenhouse.io`) |
| Stop conditions (hard-coded, not prompt-based) | login wall, CAPTCHA/bot challenge (reCAPTCHA, hCaptcha, Turnstile, Datadome markers), robots/ToS denylist, unknown **required** field, file-upload type mismatch, any navigation off the allowlisted domain |
| Approval | before submit: `ApprovalRequest(action="application.submit", payload={fields, files hashes, url}, evidence=screenshot)` |
| Evidence | confirmation page screenshot and text, timestamp, final URL, confirmation email match (if Gmail read is enabled) |

### 3.5 PeopleIntelligenceAgent (P2, after legal review)
| | |
|---|---|
| Input | `PeopleSearchInput { user_id, company_id, posting_id \| None, roles_priority: list[RoleKind], max_contacts ≤ 5 }` |
| Output | `PeopleSearchResult { contacts: list[ContactCandidate] }` where every field is a `SourcedValue[T] { value, provenance, source_url, observed_at, confidence }` |
| Rules | per-user storage only; source allowlist; no LinkedIn scraping (LinkedIn URLs only if found in a permitted source or provided by the user); `relevance_score` deterministic from role kind + team overlap with posting |

### 3.6 OutreachAgent (P2)
| | |
|---|---|
| Input | `OutreachInput { user_id, contact_id \| None, application_id, channel: Literal["linkedin_note","linkedin_message","email","follow_up"], language }` |
| Output | `OutreachDraft { channel, subject \| None, body, char_count, limits_ok, recipient: RecipientInfo(verification_status), copy_payload, profile_url \| None }` |
| Actions | `email.create_draft` (requires `draft` permission), `email.send` (requires `send` permission **and** per-message approval). LinkedIn: **copy + open profile only**, no automated action |
| Checks | channel length limits (for example LinkedIn connection note limits), no claims outside knowledge base, unverified recipient warning |

### 3.7 QualityComplianceAgent
An **independent library of gates**, invoked by the orchestrator at defined checkpoints. It has no write tools, so it can't "fix" anything and can only block or annotate.

| Gate | Checks | Type |
|---|---|---|
| `validate_job` | required fields, salary parse sanity, dates, source URL present, extraction confidence | deterministic |
| `validate_cv` | fields copied verbatim, numbers traceable, every bullet sourced, no `ai_inferred` fact used unless user-validated, then LLM judge | deterministic + LLM |
| `validate_letter` | named entities (companies, titles, technologies, numbers) ⊆ knowledge base ∪ posting, then LLM judge | deterministic + LLM |
| `check_duplicate_application` | same posting or same company+title within N days | deterministic |
| `check_contact_provenance` | each field has a source, inferred ≠ verified | deterministic |
| `check_action_authorized` | delegates to AuthorizationService | deterministic |
| `scan_untrusted_text` | injection heuristics (instructions to the model, hidden text, unusual Unicode); flagged content is still processed in quarantine and marked | deterministic + classifier |

Output: `GateResult { passed: bool, violations: list[Violation{code, severity, location, detail}] }`. Severity `block` stops the workflow, and `warn` is shown to the user.

## 4. Orchestrator
- **Triggers:** schedule (discovery), user commands (API), domain events (new posting → match).
- **Workflows (LangGraph graphs):** `prepare_application`, `(P2) submit_application`, `(P2) outreach`.
- **Simple pipelines (queue tasks, no graph):** `discover`, `match_batch`, `extract_cv`, `embed_profile`.
- **Retries:** per-step policy `{max_attempts, backoff, retry_on: [codes]}`; non-retryable errors end the run with `manual_action_required` where applicable.
- **Timeouts:** step deadlines; whole-run deadline; interrupted runs expire after 14 days (configurable).
- **Human-in-the-loop:** `interrupt()` creates an `ApprovalRequest` or `ReviewRequest`, sets `workflow_runs.status = waiting_user`, emits an activity event; `POST /approvals/{id}/decision` resumes the thread.
- **Observability:** every node writes `workflow_steps` (start/end, status, error, cost) shown in the Activity page.

## 5. LLM usage budget (expected calls per job)
| Step | Calls | Shared across users? |
|---|---|---|
| Job extraction | 1 (cached by content hash) | yes |
| Requirement extraction | 1 (cached) | yes |
| Match explanation | 1 small | no |
| CV tailoring | 1–2 | no |
| Letter | 1 | no |
| Fact judge | 1–2 | no |
Target: ≤ 8 LLM calls from discovery to approved documents for one job.
