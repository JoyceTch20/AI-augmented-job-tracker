# ADR-0012: Job discovery: per-user postings, ATS board APIs, safe page reading, daily runs

- Status: Accepted
- Date: 2026-12-08
- Phase: 2
- Refines: [ADR-0005](0005-job-sources-official-apis-only.md)

## Context
Phase 2 brings jobs into CareerPilot from two directions: the public job boards of companies the
user follows, and single jobs the user brings (a link or pasted text). Four questions had to be
settled:

1. **Shared or per-user postings?** The data model draft had global `job_postings` shared by all
   users, with a per-user `user_jobs` link.
2. **Which sources, and how are they read?** ADR-0005 rules out scraping restricted boards.
3. **How do we fetch a page a user names without letting them reach our own network (SSRF)?**
4. **How are duplicates recognised** when the same role appears on a board, through a link and
   as pasted text?

## Decision

### Postings are per user (for now)
- `job_postings`, `job_sightings`, `job_boards` and `discovery_runs` all carry `user_id` and are
  covered by row-level security like every other table (ADR-0007).
- Why not global: a pasted posting or a link can contain private text (an internal referral, a
  posting behind a login the user copied). A global table needs a visibility flag on every
  read, and one missed filter leaks it. Per-user rows make the database enforce privacy.
- Cost: two users following the same board store it twice. At MVP scale this is a few
  thousand small rows. Phase 3 caches requirement extraction by description hash, so the
  expensive part is still shared without sharing rows. We revisit if storage grows.

### Sources
- **Board sources:** Greenhouse, Lever and Ashby public job-board APIs, read as JSON.
  - Each source has a registry entry with its documentation link and a `tos_reviewed_at` date
    (`GET /job-sources`).
  - At most 500 jobs per board and 50 boards per user.
- **A link:** read once, on the user's request.
  - Greenhouse, Lever and Ashby job links are read through the board API, not the HTML page.
  - Other pages are read only if robots.txt allows our user agent (RFC 9309: no robots.txt
    means allowed; an unreachable one or a 5xx answer means refused).
  - The job is taken from the page's schema.org `JobPosting` data (JSON-LD). A page without it
    is refused with `PAGE_NOT_A_JOB`; we do not guess from free HTML.
  - 401, 403 and 429 answers are taken as "not allowed" (`SOURCE_RESTRICTED`), never retried
    another way.
- **Restricted sites** (LinkedIn, Indeed, Glassdoor, Welcome to the Jungle, APEC, Monster) are
  refused before any request, and the user is told to paste the text instead.
- **Pasted text:** the user's own copy. At least 50 characters.
- **Deferred:** France Travail and Adzuna need registered credentials. They will use the same
  `BoardReader`-style port once keys are available.

### Safe fetching (SSRF)
- `check_url` refuses:
  - non-http(s) schemes and URLs with credentials;
  - ports other than 80 and 443;
  - IP literals that are not public;
  - `localhost`, `.local`, `.internal` and similar names.
- **At connect time**, a custom network backend (`PublicOnlyBackend`) resolves the host and
  refuses non-public addresses (private, loopback, link-local, multicast, reserved,
  IPv4-mapped). This closes DNS-rebinding: the address checked is the address connected to.
- Redirects are followed by hand (at most 3), and each target is checked again.
- Bodies are capped while streaming (2 MB pages, 20 MB board JSON, 500 KB robots.txt);
  timeouts are 10 s (5 s to connect).
- An import-architecture contract keeps outbound HTTP for job sources inside
  `jobs.infrastructure`.

### Untrusted content
- Descriptions are converted from HTML to plain text on the server (scripts and styles
  dropped) and shown as plain text. The web app never renders them as HTML.
- Links reach the browser only if they are http(s) (`safe_link` on the server, `safeHref` in
  the client), and open with `rel="noopener noreferrer nofollow"`.
- No language model reads postings in Phase 2. Requirement extraction (Phase 3) will follow
  the quarantine rules in 06-security §5.

### Deduplication
In order, for each incoming posting:
1. **Same sighting:** same source and external id. Update it.
2. **Same fingerprint:** SHA-256 of normalised company, title and location.
3. **Near-duplicate.** All of these must hold:
   - same normalised company;
   - same normalised title (seniority and gender markers such as "(H/F)" removed);
   - same location, or one of them has none;
   - 64-bit simhash of the description within 3 bits.
4. Otherwise a new posting.

A merged posting keeps every sighting, so the user sees where it was found.

### Closing
After a board is read, a posting from that board is closed only if **none** of its sightings
on that board is still listed. A posting stays open while any of its board ids is still
listed. Closed postings are kept, hidden by default and shown as "No longer listed".

### Runs and scheduling
- **"Search now":** at most once every 10 minutes per user (`DISCOVERY_COOLDOWN`).
- **Daily search:** a periodic worker task runs every hour (minute 17). It asks the database
  which users are due (an enabled board, and no run in the last 23 hours) through
  `due_discovery_users`, a security-definer function that returns user ids only. Then it
  starts each run inside that user's tenant.
- **Title filter:** a board posting is kept only if its title matches one of the user's target
  titles. Without targets, everything is kept.
- **Failures:** each board's failure is recorded on the run and on the board (`last_error`),
  and the other boards carry on.
- **Imports:** 30 link or text imports per user per hour.

## Alternatives
- **Global postings with a visibility flag:** rejected for now (above).
- **Headless browser for pages without JSON-LD:** rejected. It is brittle and too close to
  scraping. Pasting stays the fallback.
- **Following redirects inside httpx with an event hook:** rejected. Checking happens too late
  for the connection, and our connect-time backend covers DNS answers.
- **A Redis-based scheduler:** not needed. procrastinate periodic tasks on Postgres (ADR-0003).

## Consequences
- \+ Privacy is enforced by the database. SSRF is defended at two layers. No restricted site
  is ever contacted.
- \+ Sources are pluggable behind `BoardReader` and `PageReader`.
- − Postings are duplicated across users who follow the same board.
- − Pages without structured job data need pasting.
- − Coverage beyond ATS boards waits for France Travail and Adzuna credentials.
