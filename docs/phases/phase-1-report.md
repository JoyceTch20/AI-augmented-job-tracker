# Phase 1 report: Profile & professional knowledge

> Date: 2026-12-07 · Branch `phase-1/profile-knowledge` · Status: **part A done (no AI). Part B not started.**

Phase 1 is split in two.
- **Part A** (this report) builds what the AI will write into: the knowledge base, documents, text extraction, and the pages to see and edit all of it.
- **Part B** adds Claude extraction from CVs into suggestions, the review flow, onboarding and the LLM budget. It needs an Anthropic API key, which you put in `apps/api/.env` yourself; it should never go in the chat.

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

## Part B (next)
- **LLM extraction.** Claude reads a CV's extracted text and proposes facts as suggestions, each with the exact quote it came from and a confidence.
  - Every quote is checked against the text; a fact without a matching quote is dropped.
  - Explicit consent is needed before any document is sent to the AI (GDPR).
  - An `llm_calls` table tracks usage against a per-user budget.
- **Review.** Accept, edit-then-accept, or reject on the Background page. The list is already built.
- **Onboarding stepper:** profile, then CV upload, then review.
- **What I need from you:** an Anthropic API key in `apps/api/.env` (`CP_ANTHROPIC_API_KEY=...`), added yourself, not pasted in the chat.

## How to run locally
See the README "Development" section. ClamAV is optional locally: without `CP_CLAMAV_HOST` uploads are marked "not virus-scanned".
