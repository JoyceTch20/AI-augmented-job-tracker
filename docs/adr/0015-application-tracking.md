# ADR-0015: Application tracking: one state machine in code, manual submission, derived stats

- Status: Accepted
- Date: 2026-12-08
- Phase: 5
- Refines: the state machine in [04-data-model §4](../04-data-model.md#4-application-status-state-machine-deterministic),
  FR-05.1 to FR-05.3 and FR-09 in the [PRD](../01-prd.md)

## Context
Phase 5 makes CareerPilot usable for a real job search: follow each application from "I want
this job" to an outcome, keep notes and interviews, see the pipeline, and get everything ready
to apply. Three constraints shape it:

1. **Nothing is submitted without the user.** Automated submission (FR-05.4) is P2. In this
   phase the user applies on the employer's site and tells CareerPilot it is done.
2. **The builder already has its own lifecycle** (building, review, approved, discarded). The
   application status must follow it without the builder knowing that tracking exists.
3. **Statistics must be explainable.** A response rate that cannot be traced back to events is
   not trusted, and silently wrong numbers are worse than none.

## Decision

### A `tracking` module owns applications
- Tables: `applications` (one per job and user), `application_events` (append-only history),
  `interviews`, `application_notes`. All have row-level security and composite foreign keys
  to the user's own rows. The app role cannot update or delete events.
- Statuses: `qualified`, `documents_generated`, `awaiting_user_validation`, `ready_to_apply`,
  `manual_action_required`, `submitted`, `interview`, `offer_received`, `rejected`, `closed`.
  `discovered` and `analyzed` stay on the job (jobs and matching), as designed.
- An application is created when the user tracks a job, or when they start a draft for it.

### The transition table in code is the only source of truth
- `TRANSITIONS` maps each status to the statuses it may move to, and says who may make the move:
  the user, or the builder. Document stages (`documents_generated`, `awaiting_user_validation`,
  `ready_to_apply`) are reached only through the builder.
- Additions to the original diagram, each needed in practice:
  - `qualified → submitted`: you applied with your own documents.
  - `ready_to_apply → awaiting_user_validation` (draft reopened) and back to `qualified`
    (draft discarded).
  - `submitted → offer_received`, and `→ closed` from every open status (withdrawn, no
    response, not applying).
- `closed` needs a reason from a fixed list (`accepted_offer`, `declined_offer`, `withdrew`,
  `no_response`, `not_applying`, `other`).
- The user may **force** any other move with a written reason (3 to 500 characters). The event
  records `forced = true`. Forcing is how mistakes are corrected; it never bypasses the
  submission rule below.
- Every move is one event row with from, to, actor (`user` or `agent:builder`), reason and time,
  written in the same transaction as the status change. A status and its history cannot drift.

### The builder notifies tracking through a listener
- The composition root registers a listener on the builder. After each draft status change
  commits, tracking moves the application: review → `awaiting_user_validation` (through
  `documents_generated`), approved → `ready_to_apply`, reopened → `awaiting_user_validation`,
  discarded → `qualified`.
- The sync never moves an application that is already `submitted` or later: those statuses
  belong to the user.
- If the sync fails, the builder's action stands, and the error is logged. The application
  shows the draft's status next to its own, so a mismatch is visible.

### Submission is manual; the package prepares it
- **Apply method** (FR-05.1) is detected without a model from the job's sources and its apply
  link: Greenhouse, Lever or Ashby boards and hosts, a `mailto:` link, another web form, or
  unknown. The reason is shown.
- **The package** (FR-05.2) lists the approved PDFs (with their hashes), answers to common
  form fields taken only from the profile and preferences (each answer names its field; a
  missing value says "not set", never a guess), a checklist, the apply link and instructions
  for the method.
- **Mark as submitted** (FR-05.3) records the date, the documents used (the approved draft, or
  "my own") and an optional proof: a file uploaded as an `evidence` document, scanned like
  every upload. Submitting before the documents are approved is allowed, and the response says
  so in a warning.
- `application.submit` stays unimplemented in the permission registry: CareerPilot has no way
  to submit for you yet, so there is nothing to approve.

### Statistics are computed from events
- Funnel: how many applications ever reached each stage (from events, so later moves do not
  erase earlier stages).
- Response rate: submitted applications that reached `interview`, `offer_received` or
  `rejected`, divided by all submitted ones. Shown with both counts.
- Time in stage: median days between entering and leaving each status, over closed intervals
  only.
- Computed on request for one user from their events (pure functions, unit-tested). No stored
  aggregates to fall out of date.

## Consequences
- The builder is unchanged except for one optional listener.
- History is complete but grows by a few rows per application; that is small.
- Automated submission (Phase 7) will move `ready_to_apply → submitted` or
  `→ manual_action_required` as a new actor (`agent:applicant`) behind the existing approval flow.

## Alternatives considered
- **Derive the application status from the draft on each read.** Rejected: user statuses
  (interview, rejected) have no draft equivalent, and history would be lost.
- **Put the status on `job_postings`.** Rejected: jobs would own a workflow it does not run,
  and every job would carry tracking fields.
- **Free transitions with no table.** Rejected: the PRD asks for allowed transitions, and
  statistics depend on stages being reached in order.
