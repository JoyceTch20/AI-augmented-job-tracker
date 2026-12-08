# Phase 1 report: Profile & professional knowledge

> Dates: 2026-12-07 (part A), 2026-12-08 (part B) · Branch `phase-1/profile-knowledge` · Status: **done. AI extraction is tested with a stand-in for Claude; a real Claude call has not been made (no key configured).**

Phase 1 is split in two.
- **Part A** builds what the AI will write into: the knowledge base, documents, text extraction, and the pages to see and edit all of it.
- **Part B** adds Claude extraction from CVs into suggestions, the review flow, onboarding and the LLM budget (see "Part B" below).

## What was built

### Knowledge base ([ADR-0009](../adr/0009-knowledge-facts-as-validated-json.md))
- **Profile and job preferences.** One validated JSON row each per user, with edit history. A save that changes nothing records nothing.
- **Facts.** Experience, achievements, education, projects, skills, certifications and languages live in one `facts` table.
  - Each kind has a strict schema in the domain: dates in order, `https` links only, ISO codes, no unknown fields.
  - Achievements hang off one of the user's own experiences.
  - A user's skill names (case-insensitive) and languages are unique.
- **Provenance.** Every fact says where it came from: entered by the user, extracted from a document, inferred by AI, or confirmed by the user.
  - Agents can only propose suggestions, or update facts that are still machine-made. Facts the user entered or confirmed refuse them (`FACT_PROTECTED`).
  - When the user edits a machine-made fact, it becomes "confirmed".
  - Accepting a suggestion keeps its source quote and confidence.
- **History.** Every change is in `fact_revisions`: who (you, CareerPilot or `agent:<name>`), what operation, the before and after values, and why. The application role can only read and insert there, never update or delete.

### Documents ([ADR-0010](../adr/0010-document-storage-and-processing.md))
- **Upload and versions.** Upload a CV, certificate or proof, and add new versions of it.
  - The file type is decided from its content, never from its name or what the browser claims.
  - Allowed types depend on the document kind.
  - Limits: 10 MB per file, 200 MB per user.
  - Word files are checked for zip bombs before anything opens them.
- **Malware scan.** ClamAV checks every file in the worker before it can be downloaded or read.
  - Infected files are deleted at once.
  - If ClamAV is unreachable, the scan is retried for about 1.5 hours, then the file is blocked. It is never let through.
  - Production refuses to start without ClamAV.
- **Text extraction** from PDF, Word and LaTeX runs in a separate child process with CPU, memory and time limits.
  - Failures give a reason: password-protected, no text (a scanned image), unreadable, or too slow.
  - LaTeX comments are dropped, because they often hold private notes.
- **Downloads** always come as attachments, with headers that stop the browser from rendering or sniffing them.
- **Storage.** Files live on a volume behind a storage port, so an S3 adapter can replace it later.
- **Live updates.** Status changes arrive as `document.status` events on the live stream.

### Web
- **Profile** page: about-you and job-search forms, each with its history.
- **Background** page: every kind of fact, with achievements under their experience.
  - Add, edit, confirm, delete, and view history.
  - Badges show where each fact came from; machine-made facts say "please check" and show their source quote.
  - A "To review" list for suggestions appears when there are any. Nothing creates suggestions until part B.
- **Documents** page: upload by type, see each file's status as it updates live, view the extracted text, download, add a new version, see earlier versions, delete.
- **Error messages.** Validation errors name the field by its label in plain words, for example "Please check: Country has the wrong format."

### Infrastructure
- Compose:
  - new `clamav` service (`clamav/clamav:1.4`, signatures on a volume);
  - new `documents` volume shared by api and worker;
  - `CP_STORAGE_DIR` and `CP_CLAMAV_HOST` set for both;
  - the worker waits for ClamAV to be healthy.
- The API image creates `/data/storage` owned by the app user.
- `export_openapi` now writes only the JSON to stdout. Start-up logs were leaking into the contract file.
- Baseline security headers no longer duplicate or override headers a route sets itself.

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests against PostgreSQL 16 with the runtime role subject to RLS | **191 passed** |
| `ruff` lint + format, `mypy --strict` (99 files), `import-linter` (8 contracts) | clean |
| OpenAPI contract regenerated; typed web client regenerated | done |
| Web: `tsc`, `eslint --max-warnings 0`, `vitest` (39 tests), `next build` | clean, all 13 routes build |
| Dev database migrated to `0006` | done |
| Manual check in a browser (API, worker, web and Postgres running locally) | see below |

**What the browser check covered:**
- **Profile:** an invalid country showed a field-level error.
- **Background:**
  - An end date before the start was refused in plain words.
  - Once fixed, the experience saved as "Entered by you".
  - I added an achievement under it and opened its history.
- **Documents:**
  - Uploaded a LaTeX CV through the form. The worker processed it, the status updated to "Text ready", and the extracted text showed without the private comment.
  - The download returned the right headers through the web proxy.
  - An executable renamed `cv.pdf` was refused with "This file type is not accepted here".

**Security properties covered by tests:**
- **Knowledge:**
  - Cross-tenant 404s on every fact, profile, history and suggestion endpoint.
  - RLS hides every knowledge table with no or another user's context.
  - A raw insert cannot hang an achievement off another user's experience (composite foreign key).
  - The runtime role cannot update or delete revisions.
  - Agents cannot overwrite what the user entered or confirmed.
- **Documents:**
  - Cross-tenant 404s on list, detail, download, text, new version and delete, including a crossed document and version id pair.
  - Raw inserts cannot attach a version to, or cite as a fact's source, another user's document.
  - Nothing is downloadable or readable before a clean scan.
  - Infected bytes are removed from disk.
  - A scanner outage reschedules the job and then fails closed.
  - Zip bombs, path entries, disguised executables and oversized files are refused.
  - Upload needs a session and the CSRF token.
- **Extraction:**
  - Real PDF, DOCX and TeX files built in the tests.
  - Encrypted and text-less PDFs give their reasons.
  - A hanging child is killed by the timeout, and a CPU-spinning child by the kernel limit.

### Not verified
- **The Compose stack, including the new ClamAV service, has not been run.** Docker isn't installed on this machine. The file parses and the settings are in place. Expect possible small fixes on the first run, and the first ClamAV start takes a few minutes while it downloads signatures.
- Real ClamAV verdicts. The protocol is tested against a local fake `clamd`, and the integration tests use a fake scanner. Locally the dev fallback ran: the UI labels those files "Not virus-scanned".
- The memory limit on extraction is enforced on Linux only. On macOS, where the tests ran, only the CPU limit and the timeout apply, and both are tested.
- Browsers without a month picker (Safari, Firefox desktop) show a text box for months. The hint asks for "year and month", but the expected `2024-05` format is only explained by the error if it's wrong.

## Deviations from the documents (and why)
- **One `facts` table instead of one per kind** (ADR-0009). The provenance, history and suggestion rules are written once, and the database still checks parents, ownership and uniqueness.
- **No global skills table, `skill_evidence` or `company_preferences` table yet.** They are needed by matching (Phase 3), not by the profile.
- **Embeddings move to Phase 3**, with their first consumer.
- **Local volume instead of MinIO; downloads through the API instead of signed URLs** (ADR-0010).
- **Not accepted yet:** generated documents and ZIP LaTeX projects. They come with the application builder (Phase 4).
- **API paths:** `/facts/...`, `/preferences` and `/suggestions` instead of `/profile/...` (05-api updated).

## Known limits
- The upload quota check is not serialised: two simultaneous uploads can together pass 200 MB by at most one file.
- The language list in the form covers 12 common languages. The API accepts any ISO 639-1 code.
- Deleting an account does not yet delete its stored files (retention work, Phase 9).

## Part B: AI extraction ([ADR-0011](../adr/0011-ai-cv-extraction.md))

### What was built
- **Backend module `extraction`** (domain, application, infrastructure, api):
  - Consent (`ai_consents`, versioned notice), call log and budget (`llm_calls`, append-only), runs (`extraction_runs`, one active per version). Migration `0007`.
  - `ClaudeFactExtractor`: one `messages.create` call to `claude-opus-5-5` with a JSON-schema output, server-side fallbacks, the CV in a delimited block, no tools. Refusals, cut-off replies, invalid output, auth and network errors map to clear run errors, with billed tokens recorded.
  - Grounding: an item survives only if its quote is in the CV text and its fields validate. Known facts and pending suggestions are not proposed again.
  - Suggestions are stored in one transaction (`KnowledgeService.propose_many`). Achievements hang off their experience's suggestion and wait for it.
  - Two new import-linter contracts: nothing but the composition root depends on extraction; the Anthropic SDK stays in its infrastructure.
- **Web:**
  - Documents: the AI notice and "I agree", then "Find facts with AI" on each CV, with live status (`extraction.status` events), spending this month, and "Withdraw agreement". When the server has no key, a plain note says AI is off.
  - Background: suggestions grouped under their experience, with the CV passage, an "Unsure" flag under 60% confidence, and Accept / Edit (then accept) / Reject. An achievement's Accept is disabled until its experience is accepted.
  - Dashboard: a "Getting started" checklist (profile, CV, review facts, preferences) computed from existing data. The planned `/onboarding` endpoints were not needed.

### Verification (part B)
| Check | Result |
|---|---|
| Backend tests (PostgreSQL 16, RLS role) | **222 passed** (31 new) |
| `ruff`, `mypy --strict` (112 files), `import-linter` | clean, **10 contracts** kept |
| Web: `tsc`, `eslint`, `vitest` (**44 tests**), `next build` | clean |
| Dev database migrated to `0007` | done |

**New tests cover:**
- **Flow:** consent required, outdated notice refused, consent withdrawn before the worker runs (nothing sent), not configured, non-CV refused, budget refused, in-flight run returned instead of a second one.
- **Grounding:** an item quoting text not in the CV and an invalid language code are dropped; an en dash in a quote still matches the CV's hyphen.
- **Review:** the achievement waits for its experience; edited acceptance keeps the link and the quote; a second run proposes nothing already known.
- **Billing:** the call is logged with its cost ($0.032 for 3k in / 1k out); a refusal is still billed and recorded.
- **Claude adapter**, against a mocked HTTP API: model, `max_tokens`, `fallbacks: "default"` with its beta header, effort, JSON-schema format, the system prompt and the `<cv>` wrapping; refusal, truncation, invalid output, 401, 529, 400 and connection failure.
- **Security:** AI tables hidden from other users and with no tenant set; `llm_calls` cannot be updated or deleted by the app role; a raw insert cannot hang a suggestion off another user's suggestion or start a run on another user's document.

**Browser check** (real API, worker, web and Postgres; no request sent to Anthropic):
- With the API's AI address pointed at a closed local port: "I agree", then "Find facts with AI". The worker failed to connect, the run ended as failed, and the page updated live with "The AI service is unavailable. Try again later."
- With the test extractor in place of Claude, through the real service and database: a run proposed 3 suggestions and dropped 1 invented item. On the Background page the achievement showed under its experience, disabled until the experience was accepted. I edited the experience's title and accepted it; the achievement then became acceptable and landed under it. Both show "Confirmed by you".
- Dashboard: the checklist showed the right steps done and to do.

### Not verified (part B)
- **A real Claude call.** No API key is configured here. The request shape is tested against a mock built from the SDK, but the first real run may need small fixes, and the quality of the extraction on real CVs is unmeasured. Next step once a key is in place: run it on a few real CVs and look at what is dropped and why.
- The cost estimate uses the list prices in `extraction/domain/model.py`. If a fallback model serves a request, the cost is computed with that model's price only when it is in the table; otherwise the most expensive known price is used.

### What I need from you
To use AI extraction, add `CP_ANTHROPIC_API_KEY=...` to `apps/api/.env` yourself, not in the chat, then restart the API and the worker. Optional: `CP_LLM_MONTHLY_BUDGET_USD` (default 5).

## How to run locally
See the README "Development" section. ClamAV is optional locally: without `CP_CLAMAV_HOST` uploads are marked "not virus-scanned".
