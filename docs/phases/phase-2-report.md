# Phase 2 report: Job intake & discovery

- Date: 2026-12-08
- Branch: `phase-2/job-discovery`
- Decision record: [ADR-0012](../adr/0012-job-discovery.md)

## What was built

### Backend module `jobs` (domain, application, infrastructure, api)
- **Sources:**
  - Greenhouse, Lever and Ashby public board APIs, in a registry with docs links and
    `tos_reviewed_at`.
  - A link the user gives:
    - ATS job links go through the board API;
    - other pages are read only if robots.txt allows it, and only their schema.org
      `JobPosting` data is used.
  - Pasted text.
  - Restricted sites (LinkedIn, Indeed, Glassdoor, WTTJ, APEC, Monster) are refused before any
    request.
- **Safe fetching:**
  - URL checks; a connect-time public-IP check in the HTTP backend (against DNS rebinding);
  - redirects checked one by one (at most 3); size caps; short timeouts;
  - an identifiable user agent.
- **Postings, per user:**
  - HTML is converted to plain text on the server.
  - Deduplication by sighting, then fingerprint, then near-duplicate. A near-duplicate needs
    the same company and normalised title, a compatible location, and a simhash within 3 bits.
  - A posting is closed when it leaves every board listing that showed it.
  - Shortlist, dismiss, star; filters and search.
- **Discovery runs:**
  - "Search now", at most once per 10 minutes.
  - A daily run, started by an hourly worker task through the `due_discovery_users`
    security-definer function.
  - Title filter from the user's target titles.
  - Per-board errors recorded without stopping the run.
  - Live `discovery.status` events.
- **Limits:** 30 imports per hour; 50 boards per user; 500 jobs per board.
- **Migration `0008`:**
  - four tables with RLS;
  - a composite FK from sightings to postings;
  - no `DELETE` on postings for the app role.
- **Import contracts:** two new ones (12 in total). Only the composition root depends on jobs,
  and outbound HTTP for job sources stays in jobs infrastructure.

### Web
- A new **Jobs** page (nav link):
  - **Company boards:** follow by address or name (a pasted board URL sets the type), pause,
    unfollow, last read and errors in plain words, "Search now", and the latest run's summary.
  - **Add a job:** from a link, or by pasting the text.
  - **Feed:**
    - lists: To review, Shortlisted, Starred, Dismissed, All;
    - search and filters (source, work mode, show closed); paging;
    - each card has Star, Shortlist, Dismiss and Back to review, and opens a detail with the
      plain-text description, source links and the apply link.
- Live updates for runs, jobs and boards over SSE.
- The dashboard checklist gained "Follow the companies you like".

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests (PostgreSQL 16, RLS role) | **270 passed** (48 new) |
| `ruff`, `ruff format`, `mypy --strict` (129 files), `import-linter` | clean, **12 contracts** kept |
| Web: `tsc`, `eslint`, `vitest` (**52 tests**), `next build` | clean |
| Dev database migrated to `0008`; OpenAPI exported, client regenerated | done |

**New tests cover:**
- **Boards:**
  - follow (name read from the board);
  - duplicates are case-insensitive and refused before any request;
  - missing board; bad token; wrong kind; pause and unfollow.
- **Discovery:**
  - title filter;
  - the same job on two boards merged into one posting with two sightings;
  - a different city not merged;
  - closing only when every listing is gone;
  - cooldown; per-board errors with the other boards still read.
- **Links:**
  - restricted sites, private IPs, non-standard ports, credentials and bad schemes are refused
    without any request;
  - redirects to a private address are refused;
  - robots.txt disallow, missing robots (allowed), and robots answering 5xx or unreachable
    (refused, and the page is never requested);
  - pages without JSON-LD; ATS links read through the API.
- **Pasted text:** merges with a known job; too-short text refused; work mode taken from the
  location.
- **Decisions and filters:** search wildcards are literal.
- **Daily schedule:** due users only; recent searchers and users with no boards are skipped.
- **Privacy:** another user's jobs, boards and runs are invisible; following the same board
  gives that user their own copy.
- **Database security:**
  - RLS hides all four tables with no tenant or another tenant;
  - updates touch nothing of another user's;
  - a sighting cannot point at another user's posting; another user's run cannot be written;
  - the app role cannot delete postings;
  - the scheduler function returns user ids only.
- **Unit tests:** HTML to text, normalisation, fingerprint, simhash and near-duplicates, URL
  checks (IPv4-mapped addresses included), ATS link recognition, and the three ATS parsers and
  JSON-LD (including `@graph`).
- **Contract:** no two API models share a schema name. This caught the jobs `RunOut` silently
  renaming the orchestration one in the web client.
- **Web:** board address parsing, safe links, run summaries, error wording, feed query and job
  metadata.

**Browser check** (real API, worker, web and Postgres; dev data):
- The dashboard showed the new checklist step.
- On Jobs:
  - A pasted job appeared at once with its detail open. A `<script>` tag in its text showed as
    plain text.
  - Star and Shortlist stuck, and the job moved to the Shortlisted list.
  - A LinkedIn link was refused with "This site does not allow automated access. Copy the job
    description and paste it." with no request to LinkedIn.
  - A LinkedIn company address in the board form was refused in the page.
  - "Search now" stays disabled until a board is followed.
- The check found one gap: a pasted job's work mode was not detected from its location. It is
  now fixed and tested.
- Checking this report against the tests found a second gap. When robots.txt could not be
  reached (a network error rather than a 5xx), the page was treated as allowed. RFC 9309 says
  to assume full disallow. It now refuses, and is tested.

### Not verified
- **Reading real boards and pages.** All source tests use recorded payloads served by a fake
  web, and the browser check did not contact any external site. The first run against real
  Greenhouse, Lever and Ashby boards may show format differences.
- **The daily task in a long-running worker.** It is tested by calling `schedule_due()`
  directly. The hourly trigger (procrastinate periodic task) is configured but was not watched
  firing.

## Deviations from the documents (and why)
- **Postings are per user, not global** (ADR-0012): privacy by the database rather than a
  visibility flag on every read. Requirement extraction will be cached by description hash in
  Phase 3 instead.
- **France Travail and Adzuna are deferred:** both need registered API credentials.
- **No LLM reads postings in this phase.** The planned "quarantined extraction" moves to Phase
  3 with requirement extraction. Phase 2 uses the structured data the sources provide.
- **Endpoints:**
  - Decisions are one `PATCH /jobs/{id}` instead of `/shortlist`, `/dismiss` and `/star`.
  - Sources are `/job-sources` plus `/job-boards`.
  - The import limit is 30 per hour instead of 50 per day, because each import is a fetch the
    user waits for.

## Known limits
- **Pages without schema.org job data** cannot be imported by link; the user pastes them.
- **Near-duplicate merging** needs the same normalised company and title. The same role
  retitled across sources stays separate.
- **Title filtering** is a word match on target titles, not semantic. Phase 3 matching replaces
  it with scoring.

## What I need from you
Nothing to unblock this phase. To widen coverage later, France Travail and Adzuna API
credentials would go in `apps/api/.env` (added by you, never in chat).
