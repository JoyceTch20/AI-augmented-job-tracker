# ADR-0013: Deterministic, explainable matching from confirmed facts

- Status: Accepted
- Date: 2026-12-08
- Phase: 3
- Refines: the JobMatchingAgent design in [03-agents](../03-agents.md#32-jobmatchingagent)

## Context
Phase 3 gives each job a compatibility score with an explanation the user can check. The
original design used embeddings for skill similarity (≥ 0.82 matched, 0.65 to 0.82
transferable), an LLM for requirement extraction and skill normalisation, and an LLM for the
explanation. Four facts changed the picture:

1. **No API key is configured yet**, and every LLM call needs the user's consent and budget
   (ADR-0011). Matching runs on every new posting, for every user. Making it depend on a model
   would make the core feature unavailable without consent and costly at scale.
2. **Embedding thresholds are hard to explain.** "0.79 similar" means nothing to a user, and
   the threshold would have to be tuned on data we do not have. A wrong "transferable" on a
   CV-adjacent decision is worse than a missed one.
3. **Postings are per user** (ADR-0012), so a "global, cached extraction" has no shared row to
   attach to.
4. **The truthfulness rule:** only facts the user entered or confirmed may be used. An
   extraction suggestion is not evidence.

## Decision

### Skills: a curated taxonomy, not embeddings
- About 115 skills with English and French aliases, a family (e.g. "frontend framework",
  "relational database") and implications (Next.js implies React and JavaScript; PostgreSQL
  implies SQL).
- **Matched:** the user has the skill or a skill that implies it.
- **Transferable:** the user has a skill in the same family (Vue.js for React). It counts for
  half, and the breakdown names the skill it comes from.
- **Missing:** otherwise.
- Ambiguous words need care. Excel, Go, R, C, Spring, Tableau and Swift match only with the
  right case and context. Bare "vue", "rest" and "express" are not aliases. Tests pin the
  traps: "you excel at", "Go to our website", "R&D", "un tableau de bord", "the rest of".

### Requirements: read deterministically from the posting
- Skills, as required or nice to have, decided by section headings ("Nice to have", "Atouts")
  and line markers ("a plus", "souhaité"). A skill required anywhere is required.
- Minimum years (the largest lower bound near "experience", capped at 15), degree level and
  whether it is mandatory, languages with level and mandatory status (clause by clause),
  work-permit wording, contract, seniority from the title, country from the location.
- `EXTRACTOR_VERSION` is part of the staleness hash, so improving the reader rescores.

### The candidate: confirmed facts only
- Only facts with provenance `user_provided` or `user_validated` are read. Each matched skill
  carries the ids of the facts that show it.
- Experience is measured on merged date spans, so overlapping jobs are not counted twice.
  Internships, apprenticeships and part-time jobs count for half.
- Experience counts only **relevant** spans: those that used a skill the posting asks for, or
  whose title shares a non-generic word with the posting's title.

### Score: a weighted average of what is known
- Ten dimensions: skills, experience, education, projects, responsibilities (keyword
  overlap), industry, seniority, location, contract and preferences.
- A dimension with no data on either side is left out of the average. It lowers the
  **confidence**, not the score.
- **Substance gate:** without skills, experience or education known, there is no score at all.
  Logistics alone (location, contract) cannot make a job look compatible.
- **Eligibility flags never change the score.** Work permit, mandatory language, mandatory
  degree and excluded company are shown for the user to check.
- Three presets set the weights: Balanced (skills 35), Skills first (50) and My preferences
  first (25). `ENGINE_VERSION` and `CONFIG_VERSION` are recorded with every result.
- **The explanation is built from the breakdown**, in plain sentences. It is never generated
  first and justified afterwards.
- The wording is "compatibility with your profile", never a chance of being hired.

### Storage and freshness
- `match_results` holds one row per user and posting, with the full result as JSON, the
  profile hash and the posting hash. `match_settings` holds the user's preset. Both have RLS,
  and a composite foreign key keeps a result on the user's own posting.
- `job_postings.match_score` and `match_confidence` are a denormalised copy so the feed can
  sort by compatibility in SQL.
- **Staleness:** the profile hash covers confirmed facts, profile, preferences, preset,
  engine, config and extractor versions, and the current month (ongoing jobs grow). The
  posting hash covers its text and fields. Reading a stale match recomputes it.
- **Refresh:** new or updated postings and a preset change queue a `matching:refresh` task,
  with one pending task per user (queueing lock). The Jobs page asks for a refresh on load,
  which is a no-op when nothing is stale. A `matching.status` event updates the page.
- Dependency direction: matching depends on jobs and knowledge. Jobs exposes an
  `on_postings_changed` hook that the composition root wires to matching. An import contract
  checks that matching never calls a model or the network.

## Alternatives considered
- **Embeddings with thresholds** (the original design). Rejected for now: unexplainable
  thresholds, tuning without data, and a vector store to run. The taxonomy can later add an
  embedding fallback for unknown skills, shown as "possibly related", never as matched.
- **LLM requirement extraction.** Deferred. The deterministic reader handles structured
  postings well. An LLM pass for free-form postings can be added behind consent, as a
  suggestion the reader's output is compared with.
- **LLM-written explanations.** Rejected for the score itself. The explanation must be
  traceable to the numbers.
- **Global cached requirements.** Not needed: reading is cheap and deterministic, so each
  user's posting is read when matched.

## Consequences
- Matching works with no API key, no consent and no cost, and gives the same answer every time
  for the same inputs.
- Every statement in the breakdown can be traced to a fact id or a line of the posting.
- **Coverage is limited by the taxonomy.** A skill it does not know is neither matched nor
  missing. Adding skills is a code change with tests.
- **French and English only.** Postings in other languages read poorly.
- The golden set (20 profile and job pairs) is the guard against regressions. It was
  calibrated while being built, so it checks consistency more than ground truth (see the
  Phase 3 report).
