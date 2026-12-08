# ADR-0011: Reading CVs with Claude: consent, grounding, suggestions only, per-user budget

- Status: Accepted
- Date: 2026-12-08
- Phase: 1 (part B)

## Context
Users upload a CV (Phase 1 part A) and should not have to retype it. A language model can turn
the CV's text into experience, education, projects, skills, certifications and languages. That
raises four risks:

1. **Invented facts.** A model can produce plausible items the CV never states. Later phases write
   CVs and letters from these facts, so an invented fact becomes a false claim in an application.
2. **Prompt injection.** A CV is text written by someone else (a template, a recruiter, an
   attacker) and can contain instructions aimed at the model.
3. **Personal data leaves the system.** The CV text goes to an AI provider.
4. **Cost.** Each call costs money, and a loop or an abusive user could run up a bill.

## Decision
- **Provider and call.** Anthropic's Claude (`claude-opus-5-5` by default; `CP_LLM_MODEL`,
  `CP_LLM_EFFORT`) through the official Python SDK, one non-streaming `messages.create` call per
  run with a JSON-schema output format (`output_config.format`) generated from Pydantic models.
  We use `create`, not `parse`, so that a refusal or a cut-off reply still reports its token
  usage, which is billed. Server-side fallbacks (`fallbacks: "default"`) are on: a declined
  request is retried by the API on the recommended fallback model.
- **The CV is data.** It goes in a `<cv>` block; the system prompt says to ignore instructions
  inside it. The call has **no tools**, so injected text can at worst change the output, and the
  output is checked as below.
- **Grounding.** Every item must carry a verbatim quote from the CV. The service drops any item
  whose quote is not found in the extracted text (after normalising case, width, dashes, quotes,
  bullets and whitespace), or whose fields fail the fact schemas (ADR-0009). Dropped items are
  counted on the run (`dropped_count`).
- **Suggestions only.** What survives becomes **suggestions** (`document_extracted`, with the
  source document, quote and confidence) made by `agent:cv_extractor`. Nothing reaches the
  knowledge base until the user accepts it, possibly after editing; it then becomes
  `user_validated` and keeps its quote. Achievements found under a new experience are proposed
  under that experience's suggestion (`parent_suggestion_id`) and can only be accepted after it.
  Rejecting the experience rejects them. Items already known (a fact or a pending suggestion with
  the same identity) are not proposed again. A run's suggestions are stored in one transaction.
- **Explicit consent.** Nothing is sent before the user agrees to a short notice
  (`ai_consents`, versioned by `CONSENT_NOTICE_VERSION`; a changed notice needs a new agreement).
  Consent is checked when a run is requested and again when the worker runs it. Withdrawing it
  is immediate and audited. Text is sent only when the user clicks, for that one CV.
- **Budget.** Every call is recorded in `llm_calls` (tokens, cost in micro-dollars, outcome,
  provider request id; never the prompt or the output). The table is append-only for the
  application role. A run is refused when this month's spending plus a worst-case estimate of
  the call would pass `CP_LLM_MONTHLY_BUDGET_USD` (default $5). An unknown model is priced as the
  most expensive known one, so spending can be over-counted, never under-counted.
- **No job-level retry.** The SDK retries transient errors (3 times, with backoff). The worker
  job itself is not retried, so one request cannot be billed twice; a failed run says why, and
  the user can start it again. One run at a time per document version (partial unique index); a
  run stuck for 30 minutes is marked `stale`.
- **Off by default.** Without `CP_ANTHROPIC_API_KEY` the feature is reported as not configured
  and the UI says so; manual entry still works.
- **Boundaries.** The `extraction` module depends on documents, knowledge and governance (audit);
  nothing depends on it except the composition root, and the Anthropic SDK is only imported in
  `extraction.infrastructure` (import-linter contracts).

## Alternatives considered
- **Rules or a local parser** (section headings, regexes). Rejected: CVs vary too much, and the
  output would still need review. It may come back later as a cheap pre-pass.
- **`messages.parse`.** Rejected for this call: on a refusal or a truncated reply it raises
  before the usage can be read, so billed tokens would go unrecorded.
- **Applying extracted facts directly** with a "machine-made" label. Rejected: the knowledge base
  feeds applications, and the product rule is that the user validates what is said about them.
- **Asking the model for confidence only, without quotes.** Rejected: a confidence number cannot
  be checked; a quote can.
- **Streaming.** Not needed: output is capped at 16k tokens and the call runs in the worker.

## Consequences
- Real end-to-end extraction needs a key in `apps/api/.env`. Tests use a fake extractor, and the
  adapter is tested against a mocked HTTP API (request shape, refusal, truncation, auth and
  connection errors).
- Grounding means a fact that is implied but not written (years of experience, a skill level) is
  not extracted. That is intended: inferred facts are a later, separately labelled feature.
- Quotes are checked against the extracted text, so a poor PDF text layer (scans) yields few
  suggestions. OCR is out of scope.
- The provider receives CV text. The notice says so; the provider's data terms (no training on
  API data, DPA) are an operator responsibility listed in 06-security §9.
