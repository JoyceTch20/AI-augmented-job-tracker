# ADR-0014: Application builder: selection, not writing; a truth gate; review before approval

- Status: Accepted
- Date: 2026-12-08
- Phase: 4
- Refines: [ADR-0004](0004-cv-structured-content-and-latex-templates.md) and the
  ApplicationBuilderAgent design in [03-agents](../03-agents.md#33-applicationbuilderagent)

## Context
Phase 4 turns a job and your confirmed background into a CV and a cover letter as PDFs. The
original design had a model rank facts, rephrase bullets, write a summary and the letter, and a
second model judge the result. Four facts changed that:

1. **No API key is configured.** A builder that needs a model could not be tested end to end,
   and the rule is: no claim that a feature works unless it has been tested.
2. **The truthfulness exit criterion** is "0 unsupported claims in approved output". A model
   that rephrases can introduce a number, a skill or a title that is not in the facts. A model
   judge would reduce that risk without removing it, and it cannot be tested deterministically.
3. **LaTeX is code.** Any text that reaches the compiler unescaped can run commands or read
   files. That surface must not depend on what a model writes.
4. **Approval must bind to exact content.** "Approve" must mean "these bytes", not "whatever
   the latest version is when the request arrives".

## Decision

### The CV is a selection of your facts, copied verbatim
- Only facts you entered or confirmed are read (`user_provided`, `user_validated`).
- Experiences, projects, education and skills are ranked by relevance to the posting (skill
  hits from the matching taxonomy and word overlap) and cut to fixed limits per page count:
  - 1 page: 4 experiences, 4 bullets for the first and 2 for the others, 2 projects,
    2 education entries, 14 skills;
  - 2 pages: 7 experiences, 6 and 4 bullets, 4 projects, 4 education entries, 24 skills.
- Your most recent job is always kept, and the list stays in date order.
- Bullets are achievement texts, or sentences of the job description, copied as written.
  Labelled lists ("Skills: Python, SQL") are not used as bullets.
- Skills are in two groups: "Relevant to this role" (required skills first, then by name) and
  "Other skills" (by proficiency, then years, then name).
- No model is called. An import contract forbids the builder from importing the AI module,
  the network layer or jobs internals.

### The letter is a plain draft from fixed templates
- English and French sentence templates, in two kinds:
  - **courtesy** lines: greeting, opening, interest, closing;
  - **claim** lines: skills, current or past role, one result, education.
- Each claim line is filled only from the facts the CV already selected. A "result" is quoted
  only from an achievement fact.
- You are expected to edit it. It is stiff on purpose: it says nothing the facts do not say.

### Every line carries its sources, and a truth gate checks them
Each `Line` has `sources` (fact, profile or posting), a `kind` (claim or courtesy) and an
`origin` (generated or edited). The gate (`builder/domain/validation.py`) checks:
- **Sources:** every source exists, is a fact you confirmed, and has the right kind.
- **Copied fields:** company, title, dates and institution equal the fact.
- **Claims:** each skill, number (including number words from two to fifty, in English and
  French) and sensitive term in a claim line must appear in the text of that line's own
  sources. The job ad never counts as evidence for a claim.
- **Courtesy lines:** generated ones must match the templates exactly. Edited ones are checked
  against the posting's text, so you can rephrase them with the job's own words.

**Severity depends on who wrote the text:**
- A problem in generated text is an **error** and blocks approval. In practice it means a bug.
- The same problem in text you edited is a **warning**: you know facts the database does not.
  You must tick "I checked the warnings" to approve.
- Structural and source problems are always errors.

**The server decides the origin.** A line counts as generated only if its text, kind and
sources exactly match a generated line in an earlier version of the same document.

### Approval: exact versions, after review
- Approving sends the SHA-256 of the CV and the letter that are on screen.
- The server refuses when:
  - either hash differs from the latest version (`VERSION_CHANGED`);
  - a PDF is not ready (`NOT_RENDERED`);
  - there are errors, from validation or PDF checks (`HAS_ERRORS`);
  - warnings were not acknowledged (`WARNINGS_NOT_ACKNOWLEDGED`).
- An approved draft is frozen until "Edit again" (reopen).
- **Approving sends nothing.** Submission is Phase 5, and it will have its own approval.

### The review is a workflow interrupt
- `prepare_application` is a LangGraph workflow: build → await_review (interrupt) → finish.
- Approving or discarding the draft resumes it.
- It is not a governance approval: no third party is acted on, so the Approvals inbox is not
  used.
- The builder is attached to the workflow after construction (`DraftSteps`), which breaks the
  orchestration ↔ builder cycle.

### Rendering: Jinja-LaTeX with escaping, Tectonic in untrusted mode
- **Jinja** uses `\BLOCK{}` and `\VAR{}` delimiters, `StrictUndefined`, and `finalize=escape`,
  so every value is escaped. `escape()`:
  - escapes every LaTeX special character;
  - turns control and format characters (Unicode category C, which includes bidi overrides)
    into nothing, and newlines into spaces;
  - normalises to NFC.
- **Links** are printed as text, never as `\href`.
- **Tectonic** runs as `-X compile --untrusted` (no shell escape, no file access outside the
  build directory), with:
  - a clean environment;
  - CPU, file-size and core-dump limits;
  - a timeout, and a 5 MB cap on the PDF.
  Failures are recorded as `COMPILE_FAILED`, `COMPILE_TIMEOUT`, `COMPILER_MISSING` or
  `PDF_TOO_LARGE`.
- **PDF checks:**
  - too many pages (warning);
  - your name, companies, institutions and listed skills missing from the PDF text (error);
  - glyphs missing from the font (warning, read from the log).
- **The PDF is served** after its SHA-256 is checked against the stored record. The web app
  shows it through a `blob:` URL, so `X-Frame-Options: DENY` stays on every response.

### Storage
- `application_drafts`: one live draft per job (partial unique index). Discarded drafts are
  kept.
- `draft_versions`: numbered and immutable. Each holds the content, its SHA-256, the
  validation report, the render status and the PDF key and hash.
- Both tables have RLS, composite foreign keys to your own posting and draft, and no delete
  for the app role.

## Alternatives considered
- **A model writes and a model judges.** Rejected for now: it cannot be tested without a key,
  and a judge reduces the risk of invented claims without removing it. It can come back as
  an option that proposes edits. Those edits would be marked as machine-written and go through
  the same gate as errors, not warnings.
- **Free-text fields with a diff check.** Rejected: without sources per line, the gate cannot
  say which fact supports which claim.
- **Embedding the PDF route in an iframe.** Rejected: it needs `X-Frame-Options` relaxed on
  that route on both the API and the web proxy. A blob URL needs no change.
- **A separate LaTeX sandbox service.** Deferred. Untrusted mode, resource limits and escaping
  are tested (`\write18` does not run). A container with no network is the Phase 9 hardening.

## Consequences
- The CV and letter are only as good as the facts. Weak achievement texts give a weak CV; the
  builder does not improve wording.
- The letter is stiff, and a French letter quotes English achievements as they were written.
  Both are visible and editable.
- The gate's word lists (sensitive terms, number words) are finite. A claim in a form they do
  not cover passes unflagged. This is a residual risk; the golden attacks pin what is covered.
- CI and production need Tectonic. Its first run downloads a bundle; with
  `CP_TECTONIC_ONLY_CACHED=1` it uses only the cache. Compile tests fail, not skip, when
  `CP_REQUIRE_TECTONIC=1`.
