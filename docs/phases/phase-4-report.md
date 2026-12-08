# Phase 4 report: Application builder (CV and cover letter)

- Date: 2026-12-08
- Branch: `phase-4/application-builder`
- Decision record: [ADR-0014](../adr/0014-deterministic-application-builder.md)

## What was built

### Backend module `builder` (domain, application, infrastructure, api)
- **Content models:** `CvContent` and `LetterContent`. Every line carries its sources (fact,
  profile or posting), a kind (claim or courtesy) and an origin (generated or edited).
- **Selection:** the CV is built from facts you entered or confirmed, ranked by relevance to
  the job and cut to limits for 1 or 2 pages.
  - Your latest job is always kept.
  - Bullets are achievement texts or description sentences, copied as written. Labelled lists
    ("Skills: Python, SQL") are not used.
  - Skills are grouped as "Relevant to this role" and "Other skills".
- **Letter:** fixed English and French templates, filled only from what the CV selected. A
  "result" is quoted only from an achievement.
- **Truth gate:** checks sources, copied fields, and the skills, numbers (including number
  words) and sensitive terms in each claim against that line's own sources.
  - A problem in generated text is an error.
  - In your edited text it is a warning you must acknowledge.
  - Edited courtesy lines are checked against the job ad.
- **Rendering:**
  - three CV styles (Classic, Modern, Compact) and a letter, in Jinja-LaTeX with every value
    escaped;
  - Tectonic in untrusted mode with resource limits, a timeout and a size cap;
  - PDF checks: page count, names and companies present in the PDF, missing glyphs.
- **Workflow:** `prepare_application` builds, then waits for your review (interrupt).
  Approving or discarding resumes it.
- **Approval:** sends the hashes of the CV and letter shown on screen.
  - It is refused when they are not the latest, a PDF is not ready, there are errors, or
    warnings are not acknowledged.
  - An approved draft is frozen until "Edit again".
  - Nothing is sent anywhere.
- **Storage:** migration `0010` adds `application_drafts` and `draft_versions`:
  - RLS on both;
  - composite foreign keys to your own posting and draft;
  - one live draft per job;
  - no delete for the app role.
- **API:** 13 routes under `/cv-templates`, `/jobs/{id}/application-draft` and
  `/application-drafts/...`. Rate limits: 20 builds and 120 edits per hour. A `builder.status`
  live event.
- **Import contracts:** two new ones (16 in total). Only the composition root wires the
  builder. The builder never imports the AI module, the network layer or jobs internals.

### Web
- **Prepare:** "Prepare application" in a job's detail (language, CV style, length). It shows
  "Open the application draft" once one exists.
- **List:** `/applications` lists drafts with their status.
- **Review page** `/applications/[id]`, with CV and Cover letter tabs:
  - edit, reorder and remove bullets, jobs, projects, skills, education and letter sentences;
  - source chips on each line; issues shown on the line they concern;
  - save as a new version;
  - a PDF preview and download;
  - history with "Compare" (a text diff);
  - the approval bar, and Discard, Try again and Edit again.
- **Live updates:** an "Applications" link in the navigation; `builder.status` events refresh
  the draft.

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests (PostgreSQL 16, RLS role, **real Tectonic 0.17.0**) | **493 passed** (165 new) |
| `ruff`, `ruff format`, `mypy --strict` (166 files), `import-linter` | clean, **16 contracts** kept |
| Web: `tsc`, `eslint`, `vitest` (**64 tests**), `next build` | clean |
| Dev database migrated to `0010`; OpenAPI exported, client regenerated | done |

**New tests cover:**
- **Truthfulness golden set** (117 cases):
  - **Part A.** Four personas × every golden job × English and French × three styles. Each
    must have zero errors, use confirmed facts only, copy bullets verbatim, and leave out the
    traps. The traps are: a job that asks for Kubernetes from a user without it, an
    unconfirmed "Ghost Corp" job, and an unconfirmed "team of 12".
  - **Part B.** 22 attacks: invented skills, numbers, number words, titles, companies, dates
    and sensitive terms; a source that does not exist, is unconfirmed or has the wrong kind;
    a changed courtesy line. Each must be an error when the machine wrote it. When you edited
    it, it must be a warning, except the structural ones, which stay errors.
- **Escaping:** hostile strings (`\input`, `\write18`, `^^5c`, bidi overrides, null bytes) and
  a 5 000-case seeded fuzz; every template prints hostile values only as text.
- **Real compilation:**
  - every style in both languages, and the letter;
  - hostile text printed literally;
  - invalid LaTeX reported as `COMPILE_FAILED`;
  - `\immediate\write18` does not run in untrusted mode.
- **Selection:** order, the latest job kept, skill groups, labelled lists skipped, letter
  results only from achievements, "I also work as" for a second current job.
- **Approval gate:** every refusal code, and acknowledged warnings.
- **Service and API** (with a fake compiler):
  - build → review → edit → approve, and the workflow run ends as succeeded;
  - changed facts and errors block approval;
  - one draft per job, and replacing it;
  - a failed compile is recorded and saving again re-renders;
  - a skill the job wants but you lack stays out;
  - drafts are private.
- **Database security:**
  - RLS hides both tables with no tenant or another tenant, and another user's updates touch
    nothing;
  - a draft cannot point at another user's posting, and a version cannot hang off another
    user's draft;
  - rows cannot be written for someone else;
  - an approved draft must name its versions;
  - one live draft per job;
  - the app role cannot delete.
- **Web:**
  - line paths and the text diff;
  - approval blocked by errors, then enabled by acknowledging warnings, and the hashes it
    sends;
  - issues hidden while an edit is unsaved;
  - an approved draft is read-only.

**Browser check** (real API, worker with real Tectonic, web and Postgres; dev data):
- On the Fintechly Data Engineer job, "Prepare application" built a draft within a few
  seconds. The Classic CV PDF appeared in the preview.
- Changing "40%" to "60%" in a bullet and saving produced version 2 with this warning: "You
  wrote “60”; it is not in the facts this line comes from." The PDF re-rendered; "Compare"
  showed the change; approval stayed disabled until the warning was acknowledged. Approving
  froze the draft and the `prepare_application` run ended as succeeded.
- A French draft in the Modern style had 0 errors and 0 warnings, and its PDF rendered
  correctly.

**The browser check found three problems, now fixed:**
- A confirmed achievement reading "Skills: Python, PostgreSQL, Docker." (from an earlier CV
  extraction) was used as a bullet and quoted in the letter as "One result from this role".
  Labelled lists are now skipped as bullets, and the letter quotes results only from
  achievements.
- With two current jobs, the letter said "I currently work as" twice. The second is now "I
  also work as".
- Two jobs at the same company gave two fields the same label ("Acme point 1"). Labels now
  include the job title.

## Gaps the tests found during the phase (fixed)
- Digits inside fact ids and dates made invented numbers look supported. Ids, dates, links and
  proficiency are now excluded from the evidence text.
- Number words ("eight years") were not checked. Words from two to fifty in English and French
  are now checked; "one", "un" and "une" are not, since they are too common. While writing
  this report, "twenty-five" and "vingt-cinq" turned out to be read as one unknown word and
  skipped; hyphenated compounds now read as 25 and 21 ("vingt-et-un").
- An unchanged "Senior" from the job title in an edited greeting was flagged. Edited courtesy
  lines are now checked against the job ad.
- Skill order changed between runs (it came from a set). It is now sorted.
- A failed render had no way out. Saving the same content again now re-queues it.
- The golden test's own trap check was too crude: "12" appears in "CDD 12 mois". It now looks
  for "team of 12".

## Not verified
- **Any LLM writing.** None was built, and no API key is configured.
- **CI and the Docker image with Tectonic.** Both now install the official 0.17.0 release,
  pinned by checksum, and CI requires the compile tests. Neither was run here. The first
  compile in a fresh container downloads Tectonic's bundle, so the worker needs outbound HTTPS
  once, or a warmed cache with `CP_TECTONIC_ONLY_CACHED=1`.
- **Names in scripts the fonts lack** (Arabic, Chinese and others). Hostile Unicode compiles,
  but missing glyphs only produce a warning and blank characters in the PDF.
- **Real backgrounds at volume.** Selection was tested on four personas and the dev account.

## Deviations from the documents (and why)
- **No model ranking, rephrasing, summary, letter writing or judge** (ADR-0014). The builder
  works without a key, and the truth gate is deterministic and tested.
- **No summary line.** There is no fact to copy it from. The model supports one (a profile
  source), but the builder does not generate it.
- **No separate `latex-sandbox` service.** Tectonic runs in the worker in untrusted mode with
  limits; a network-less container is Phase 9 hardening.
- **`application_drafts` and `draft_versions`** replace `generated_documents` and
  `cv_templates`. Applications and their state machine come in Phase 5. Templates are code.
- **The review lives at `/applications/[id]`** as a draft page. The Kanban and the Package tab
  come in Phase 5.

## Known limits
- **The letter is stiff.** It is a correct first draft to edit, not a persuasive letter.
- **Mixed languages.** A French letter quotes English achievements as written. The builder
  never translates.
- **The gate's word lists are finite.** A claim in a form they do not cover (for example
  "a hundred" or "doubled") passes unflagged. The 22 attacks pin what is covered.
- **Experience descriptions** are split into sentences by punctuation. Badly punctuated text
  gives long or odd bullets; you can edit or remove them.

## What I need from you
Nothing to unblock this phase. To try it, open a job and choose "Prepare application". LLM
writing can come back later as an opt-in that proposes edits, checked by the same gate. For
that, add your Anthropic API key to `apps/api/.env` yourself, never in chat.
