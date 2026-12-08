# Phase 5 report: Tracking, inbox, dashboard and your data

- Date: 2026-12-08
- Branch: `phase-5/tracking-dashboard`
- Decision records: [ADR-0015](../adr/0015-application-tracking.md) (tracking),
  [ADR-0016](../adr/0016-data-export-and-account-deletion.md) (export and deletion)

## What was built

### Backend module `tracking`
- **State machine in code:** `TRANSITIONS` lists, for each status, where it may go and who may
  move it (you, or the application builder).
  - The document stages (being made, to review, ready to apply) belong to the builder. It
    never moves an application that is submitted or later.
  - Closing needs a reason (accepted or declined offer, withdrew, no response, not applying,
    other).
  - "Correct the status" forces any other move. It needs a written reason and is recorded as
    forced and audited.
- **Events are the history.** Every move writes an `application_events` row (insert-only for
  the app role). Statistics are computed from them:
  - the funnel counts the furthest stage each application reached;
  - any answer (interview, offer, rejection) counts the application as sent;
  - time in stage is a median over finished stays.
- **Builder link:** after each commit the builder tells tracking about a draft's status, and
  the application follows (idempotent; failures are logged, never raised). Tracking a job that
  already has a draft catches up with it.
- **Submission is manual only.** "Mark as submitted" records the date, which documents you
  used (the approved draft, or your own) and an optional evidence upload. A future date or an
  unapproved draft is refused. Nothing is ever sent.
- **Application package:** the apply method is detected from the posting without AI; only
  `http(s)` and `mailto` links are returned. Form answers come only from your profile and
  preferences; anything missing stays empty. A checklist shows what is left.
- **Interviews and notes.** Adding an interview moves an applied application to Interviewing.
  Upcoming interviews feed the Inbox.
- **Storage:** migration `0011` adds `applications`, `application_events`, `interviews` and
  `application_notes`, with RLS, composite foreign keys to your own rows, and checks on close
  reasons and forced moves.
- **API:** 14 routes, a `tracking.status` live event.

### Backend module `account`
- **Export:** a ZIP with `data.json` (every table listed in a data map, with password hashes,
  session secrets and similar columns left out) and your files. Limited to 5 a day, `no-store`,
  audited. A test reads the live schema and fails if a table with a `user_id` is missing from
  the map.
- **Deletion:** needs a recent sign-in and your email typed back. The account is marked
  deleted and every session revoked, then `purge_user()` (migration `0012`, SECURITY DEFINER,
  current tenant only, only once marked deleted) removes the LangGraph checkpoints and the user
  row, which cascades. Then your storage folder is deleted. Audit entries stay under the now
  unlinked id.
- **Integrations status** for the settings page.
- **Import contracts:** four new ones (20 in total).

### Web
- `/pipeline`: the board by status, with search, "Show closed", funnel, response rate and
  median time in stage.
- `/pipeline/[id]`: status buttons, close with a reason, "Correct the status…", the package
  (checklist, how to apply, PDFs, copyable answers), "Mark as submitted" with evidence,
  interviews, notes, history.
- "Track this job" in the job detail. Drafts are now under "CVs and letters".
- `/approvals` is the Inbox: drafts to review, applications to send, upcoming interviews, then
  approvals. The navigation badge counts it.
- `/dashboard`: tiles, what needs attention, pipeline counts, recent runs, integrations.
- `/settings/integrations` (integrations and AI usage) and `/settings/privacy` (export and
  delete). After deletion you land on the sign-in page with a notice.

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests (PostgreSQL 16, RLS role, real Tectonic 0.17.0) | **579 passed** (86 new) |
| `ruff`, `mypy --strict` (189 files), `import-linter` | clean, **20 contracts** kept |
| Web: `tsc`, `eslint`, `vitest` (**75 tests**, 11 new), `next build` | clean |
| Dev database migrated to `0012`; OpenAPI exported, client regenerated | done |

**New tests cover:**
- **State machine:** every allowed and refused move, actors, close reasons, forced moves,
  draft sync paths, never moving a submitted application backwards.
- **Package:** apply method detection, `javascript:` and other non-web links dropped, answers
  only from the profile, the checklist.
- **Statistics:** furthest-stage funnel, implied submission, medians.
- **Service and API:** track (idempotent, catches up with a draft), move, submit with and
  without evidence, interviews moving the status, notes, history.
- **Database security:** RLS on the four tables; another user's application, interview or
  note cannot be read, changed or attached to.
- **Account:** data map covers the live schema; export contents and rate limit; deletion
  removes the data, checkpoints and files and keeps the audit; `purge_user` refuses another
  tenant and an account not marked deleted.
- **Web:** status badge and board, actions offered per status, submission form, inbox items,
  live event invalidation.

**Browser check** (real API, worker, web and Postgres; dev data, Fintechly Data Engineer):
- "Track this job" on a job that already had a draft in review; the application caught up to
  "Documents to review". Approving the draft moved it to "Ready to apply".
- The package showed the checklist, both PDFs and the answers, with email and phone marked
  missing.
- "Mark as submitted" moved it to Applied with the history entry and summary.
- Adding an interview moved it to Interviewing; the interview appeared in the Inbox. A note was
  saved.
- `/pipeline` showed it under Interviewing; funnel, 100% response rate and time in stage
  matched.
- `/settings/integrations` and `/settings/privacy` rendered. `GET /me/export` returned a ZIP
  (`PK` header, `no-store`, dated file name).

**The browser check found one problem, now fixed:** tracking a job that already had a draft
showed "Shortlisted". `track` now syncs with the draft, also for an application that already
exists. Two tests were added.

## Gaps the tests found during the phase (fixed)
- A `javascript:` apply link was passed through to the package. Only `http(s)` and `mailto`
  are returned now.
- The funnel took the maximum per stage instead of the furthest stage per application.

## Not verified
- **E2E tests J1 and J2.** Not written: Playwright and its Chromium are not installed here,
  and downloading the browser needs your go-ahead. The journeys were checked by hand in the
  browser instead (above), except sign-up.
- **Account deletion in the browser.** It is covered by integration tests against the real
  database; I did not delete an account through the UI.
- **The evidence upload in the browser.** The API and its tests cover it; the browser check
  submitted without evidence.
- **Two weeks of real use**, the roadmap's MVP exit. That is yours to do.

## Deviations from the documents (and why)
- **Submission is manual only.** No `source_of_submission`; assisted auto-apply is Phase 7.
- **No drag and drop on the board.** Moves are buttons on the application page, where the
  allowed moves and reasons are clear.
- **The apply method and link are derived from the posting**, not stored.
- **No permission matrix or automation settings yet.** Nothing can act on your behalf until
  Phase 6, so there is nothing to permit.
- **Deletion is immediate**, not after a grace period (ADR-0016): export first if you want a
  copy.
- **The Inbox lives at `/approvals`** to keep existing links working.

## Known limits
- The draft page's "All applications" link still goes to "CVs and letters", not to the
  tracked application.
- Statistics are per user and only as good as the moves you record.

## What I need from you
- **E2E tests:** say if I may install Playwright and download its Chromium (about 150 MB from
  Playwright's CDN) to write and run J1 and J2.
- The Anthropic API key is still unset; add it to `apps/api/.env` yourself if you want CV
  reading, never in chat.
