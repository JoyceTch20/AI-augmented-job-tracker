# Phase 3 report: Matching

- Date: 2026-12-08
- Branch: `phase-3/matching`
- Decision record: [ADR-0013](../adr/0013-deterministic-matching.md)

## What was built

### Backend module `matching` (domain, application, infrastructure, api)
- **Skill taxonomy:** about 115 skills with English and French aliases, families and
  implications. Case-sensitive handling for names that are also ordinary words (Go, R, C,
  Excel, Spring, Tableau, Swift).
- **Requirement reader:** required and nice-to-have skills, minimum years, degree level and
  whether it is mandatory, languages per clause with level, work permit, contract, seniority,
  country, keywords. No model is called.
- **Candidate:** built only from facts you entered or confirmed. Each matched skill keeps the
  ids of the facts that show it. Experience uses merged date spans (no double counting);
  internships, apprenticeships and part-time count half; only spans relevant to the job count.
- **Score:** ten weighted dimensions. Unknown dimensions are left out and lower the confidence,
  not the score. No score without skills, experience or education. Eligibility flags (work
  permit, mandatory language or degree, excluded company) are shown and never change the score.
  Three presets. The explanation is assembled from the breakdown.
- **Storage:** migration `0009` adds `match_results` and `match_settings` (RLS, composite FK to
  the user's own posting, no delete for the app role) and a denormalised `match_score` and
  `match_confidence` on `job_postings` for sorting.
- **Freshness:** results are keyed by a profile hash and a posting hash, and recomputed when
  either changes. New or updated postings and a preset change queue one background refresh per
  user; a `matching.status` event follows.
- **API:** `GET /jobs/{id}/match`, `POST /matching/refresh`, `GET` and `PUT /matching/config`,
  and `sort=score|recent` on `GET /jobs`.
- **Import contracts:** two new ones (14 in total). Matching depends on jobs and knowledge, never
  the reverse, and never calls a model or the network.

### Web
- **Feed:** a compatibility badge on each job ("83% compatible", with "(low confidence)" when
  much is unknown), an Order select (Best compatibility, Newest), and a "Compatibility weighs"
  preset select.
- **Job detail:** the score and its confidence, the explanation, flags to check (marked as not
  changing the score), required and nice-to-have skills as chips (✓ you have it, ≈ close with
  the skill it comes from, ✗ missing), and "How the score is made" with each dimension's bar,
  weight and reason, what was not counted, and "not a chance of being hired".
- Without enough confirmed facts the detail says "Not scored yet" and links to the profile.
- The Jobs page asks for out-of-date scores to be refreshed on load; `matching.status` events
  update the feed and the open detail.

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests (PostgreSQL 16, RLS role) | **328 passed** (58 new) |
| `ruff`, `ruff format`, `mypy --strict` (144 files), `import-linter` | clean, **14 contracts** kept |
| Web: `tsc`, `eslint`, `vitest` (**56 tests**), `next build` | clean |
| Dev database migrated to `0009`; OpenAPI exported, client regenerated | done |

**New tests cover:**
- **Golden set:** 20 (profile, job) pairs across five personas (data engineer, frontend
  developer, ML student, marketer, empty profile), each with a score band, expected skill
  statuses, expected flags and a confidence ceiling. All 20 pass.
- **Skills:** detection in English and French; eight ordinary-word traps ("you excel at",
  "Go to our website", "R&D", "un tableau de bord", "the rest of", "une vue d'ensemble",
  "Express your ideas", "Spring 2027"); canonical names; implications.
- **Requirements:** nice-to-have sections and line markers, years (including sentences that
  are not about experience), degrees, languages per clause, contract, seniority, country.
- **Candidate:** unconfirmed (extracted) facts are ignored; overlapping jobs are not counted
  twice; internships count half.
- **Scoring rules:** eligibility never changes the score; missing data lowers confidence, not
  score; presets order as expected; an unknown preset falls back to Balanced.
- **Service and API:** imported jobs are scored, sorted and explained with evidence fact ids;
  staleness and presets; an empty profile gets no score; another user's match is invisible.
- **Database security:** RLS hides both tables with no tenant or another tenant; updates touch
  nothing of another user's; a result cannot point at another user's posting; a score above
  100 is refused.
- **Contract:** no two API models share a schema name (the matching `LanguageOut` collided with
  the knowledge one and was renamed before it shipped).
- **Web:** score wording and tones, skill grouping, the breakdown's content and the empty
  state; the `matching.status` event invalidations.

**Browser check** (real API, worker, web and Postgres; dev data):
- A pasted Data Engineer job (Python and SQL required, Kafka and Docker nice to have, fluent
  German required, Berlin) appeared with "83% compatible" and medium confidence.
- The detail showed ✓ Python, ✓ SQL, ✓ Docker, ✗ Kafka, the German flag marked as not changing
  the score, and the list of what was not counted.
- The worker log showed `matching_refreshed` after page load.
- Switching to "Skills first" saved the preset and recomputed the match (skills weight 50 in
  the breakdown). The score stayed 83: with only skills (0.83), experience (0.89) and
  keywords (0.6) known, both presets average to 82.8 to 82.9. Correct, but it shows that
  presets matter little on thin profiles.
- The check found one wording problem. With no languages in the profile, the flag said "it is
  not in your languages", which reads as a gap. It now says "list your languages to check"
  when none are listed. Backend tests rerun: 328 passed.

### Not verified
- **Real postings at volume.** The reader was tested on the golden-set jobs and on short test
  texts written for this phase. Real postings (long, mixed-language, badly structured) will
  show gaps in sections, years and languages.
- **Refresh at scale.** A refresh rescores at most 2 000 open jobs per user in one task. Timing
  was not measured beyond a handful of jobs.

## Honest notes on calibration
- **The golden set was calibrated while it was built.** The first run failed several cases and
  the engine was changed, not the expectations, except twice:
  - Experience counted years in unrelated jobs → only relevant spans count now.
  - A job with only logistics known (the barista case) scored 48 → the substance gate; it now
    gets no score. The expectation stayed "no score".
  - Generic title words ("engineer", "developer") made unrelated jobs relevant → ignored.
  - Expectation changed: Next.js for a React developer was expected "missing" and is
    "transferable" (same family). I judged the engine right and changed the case, with a note.
- In a unit test, one expectation was wrong: "GitHub" is an alias of Git, so "GitHub Actions"
    also finds Git.
- **Several cases sit at the edge of their band:** Spark/Scala in Lyon 65 (band 35 to 65), the
  fixed-term Paris job 90 (55 to 90), the PhD scientist 60 (20 to 60), lead frontend 57
  (25 to 60). Small weight changes will move them out. The bands check that the engine stays
  consistent; they are not ground truth from recruiters.

## Deviations from the documents (and why)
- **No embeddings and no LLM** (ADR-0013). Matching works without an API key or consent, costs
  nothing and gives the same answer every time.
- **No global requirements table.** Requirements are read during matching and kept inside the
  result.
- **No `scoring_configs` table.** Three presets in code, with the version recorded per result.
  Custom weights per user can come later.
- **Skill importance** is `required` or `preferred`; there is no third level.

## Known limits
- **The taxonomy decides coverage.** A skill it does not know is neither matched nor missing.
- **English and French only.**
- **Responsibilities** are compared by keyword overlap, a weak signal. It has a small weight
  and is never shown as a strength or weakness.
- **Salary** is not compared: most postings do not state it in a readable form.

## What I need from you
Nothing to unblock this phase. When you want LLM features (Phase 4 writes CVs and letters),
add your Anthropic API key to `apps/api/.env` yourself, never in chat.
