# 07 — Frontend: Page Structure & User Journeys

> Status: Draft · Next.js App Router · TypeScript strict · Tailwind + shadcn/ui · TanStack Query · i18n FR/EN

## 1. Information architecture

```mermaid
flowchart LR
  root["/"] --> auth["/login · /register · /reset"]
  root --> onb["/onboarding/[step]"]
  root --> app["(app) layout: sidebar + top bar + approvals badge"]
  app --> dash["/dashboard"]
  app --> jobs["/jobs"] --> job["/jobs/[id]"]
  app --> apps["/applications<br/>kanban + table"] --> appd["/applications/[id]<br/>tabs: overview · documents · package · interviews · notes · activity"]
  app --> docs["/documents"]
  app --> appr["/approvals"] --> apprd["/approvals/[id]"]
  app --> act["/activity"]
  app --> prof["/profile<br/>tabs: identity · experience · education · projects · skills · certifications · languages · suggestions"]
  app --> set["/settings<br/>preferences · matching · integrations · permissions · automation · usage · privacy"]
  app -. P2 .-> con["/contacts"]
  app -. P2 .-> out["/outreach"]
```

## 2. Pages (MVP)
| Route | Purpose | Key components |
|---|---|---|
| `/onboarding/[step]` | 7 steps: identity → contact & links → upload CV → **review extracted facts** → preferences → integrations (optional) → automation & permissions | Stepper, autosave, `FactReviewCard` (accept/edit/reject, provenance badge) |
| `/dashboard` | "What needs me?" first: pending approvals, reviews and manual actions; then new high-score jobs, pipeline summary, running agents, integration health | `ActionInbox`, `JobCard`, `PipelineSummary`, `AgentActivityList`, `IntegrationStatus` |
| `/jobs` | Feed with filters (score, source, remote, contract, location, date), sort, bulk dismiss, "Import URL" | `JobFilters`, `ScoreBadge` (tooltip "compatibility, not hiring probability"), virtualised list |
| `/jobs/[id]` | Posting (sanitised), sources and timestamps, **match explanation** (sub-score bars, matched/transferable/missing skills with evidence links), eligibility flags; actions: shortlist, prepare application, dismiss | `MatchBreakdown`, `SkillChips`, `EvidencePopover` |
| `/applications` | Kanban by status (drag = transition with confirm) and table view; stats header | `KanbanBoard`, `StatusTransitionDialog` |
| `/applications/[id]` | Documents tab: PDF preview, **fact-trace view** (click bullet → source facts), validation report, version history and diff, "request changes" with instructions. Package tab: copyable answers, files, checklist, apply link, "mark as submitted" | `PdfViewer`, `BulletTrace`, `ValidationReport`, `VersionDiff`, `CopyField` |
| `/approvals` & `/approvals/[id]` | Exact preview of what will happen (email rendering, form fields + screenshot), payload hash shown in small print, approve/reject with note | `ApprovalPreview`, `ConfirmApproveDialog` |
| `/activity` | Timeline of runs/steps, live via SSE; errors with "what to do" | `RunTimeline`, `StepStatus` |
| `/profile` | Edit all facts; provenance badges (User · From CV · AI-inferred · Validated); history per fact | `FactTable`, `ProvenanceBadge`, `HistoryDrawer` |
| `/settings/*` | Preferences, matching preset, integrations (connect/disconnect/status), permission matrix, discovery schedule, budget, usage, privacy (export/delete/audit trail) | `PermissionMatrix`, `IntegrationCard` |

**As built in Phase 4:**
- "Prepare application" sits in the job detail of `/jobs`: language, CV style and length.
- `/applications` lists the drafts.
- `/applications/[id]` has CV and Cover letter tabs. Each shows:
  - lines you can edit, reorder and remove, with source chips ("Your background", "Your
    profile", "Standard wording", "Your wording");
  - issues on the line they concern, hidden while an edit is unsaved;
  - a PDF preview through a `blob:` URL, and a download link;
  - history with a text diff.
- The approval bar echoes the content hashes and asks you to acknowledge warnings.
- An approved draft is read-only until "Edit again".
- The Kanban and the Package tab come in Phase 5.

**As built in Phase 5:**
- `/pipeline` is the board (columns by status, search, "Show closed") with funnel, response
  rate and time-in-stage. Moves are buttons on the application page, not drag and drop.
- `/pipeline/[id]`: status actions (close with a reason; "Correct the status…" forces a move
  with a reason), the package (checklist, how to apply, PDFs, copyable answers), "Mark as
  submitted" with optional evidence, interviews, notes and history.
- "Track this job" in the job detail. The draft pages moved to "CVs and letters".
- `/approvals` is the Inbox: drafts to review, applications to send, upcoming interviews, then
  approvals. The navigation badge counts it.
- `/dashboard`: tiles, what needs attention, pipeline counts, recent runs, integrations.
- `/settings/integrations` (integrations and AI usage) and `/settings/privacy` (export,
  delete). A permission matrix and automation settings wait for Phase 6, when there is
  something to permit.

**As built in Phase 6:**
- "Reach out" on `/pipeline/[id]`: new message (email, follow-up, LinkedIn note or message;
  English or French; addresses found in the posting offered, none guessed), an editor with a
  character count, issues on the saved version, and actions: copy, open in your mail app,
  download `.eml`, create a Gmail draft, "Send with Gmail…" (which shows the approval card for
  the exact email right there), "I sent it myself". LinkedIn: copy and open the profile only.
- Every address shows where it came from and "Not verified".
- Approval cards show an email as an email, with the raw payload under "Exact data".
- `/settings/integrations` has a Gmail card (connect, disconnect, reconnect when Google
  withdrew access). The permission matrix at `/settings/permissions` (from Phase 0) now lists
  the email actions as available.

## 3. UX rules
- **Action Inbox pattern:** everything waiting on the user is in one place (approvals, fact reviews, manual actions), with a count badge in the sidebar.
- **Provenance is always visible** on facts and contacts. AI-inferred content is visually distinct and never pre-checked.
- **Approvals are explicit:** approve buttons are never default-focused. Send/submit approvals show the exact rendered content. There's no "approve all" for `send`-level actions.
- **Agent feedback:** toast for completion, persistent banner for failures needing action, live step progress for runs in view.
- **Empty states** that teach (e.g. "No jobs yet: add sources in Settings or paste a URL").
- Responsive: sidebar collapses to bottom nav on mobile. Kanban becomes a status-grouped list.
- Accessibility: Radix primitives, focus management in dialogs, colour + text for status, WCAG AA contrast.

## 4. Frontend architecture
- `app/` routes (server components for layout/shell; client components for interactive views).
- Data: generated `openapi-fetch` client + TanStack Query hooks per resource (`useJobs`, `useApprovals`), SSE hook updating the query cache.
- Next.js acts as a **BFF proxy** (`/api/*` rewrites to FastAPI) so cookies stay first-party. No secrets in the frontend.
- Forms: React Hook Form + Zod schemas **generated from OpenAPI** (`openapi-zod-client`) to avoid duplicating validation.
- i18n: `next-intl`.
- Tests: Vitest + Testing Library for components; Playwright E2E for the core journeys below.

## 5. Core user journeys

### J1: First-time setup (MVP)
```mermaid
journey
  title First-time setup
  section Account
    Register / Sign in with Google: 4: User
  section Profile
    Upload CV: 5: User
    Agent extracts facts: 3: System
    Review & validate extracted facts: 3: User
    Set preferences (titles, locations, contract, salary): 4: User
  section Control
    Review default permissions: 4: User
    First discovery run starts: 5: System
```

### J2: From discovery to application (MVP)
```mermaid
sequenceDiagram
  actor U as User
  participant FE as Web
  participant API
  participant WK as Worker
  U->>FE: Opens dashboard (new jobs, scored)
  U->>FE: Opens job, reads match explanation
  U->>FE: "Prepare application"
  FE->>API: POST /applications + /prepare
  API->>WK: enqueue prepare_application
  WK-->>FE: SSE progress (select → draft → validate → compile)
  WK-->>API: interrupt: review documents
  FE-->>U: Inbox item "Review CV & letter"
  U->>FE: Inspects bullets ↔ source facts, edits one bullet, approves
  FE->>API: resume run
  WK-->>FE: Package ready
  U->>FE: Copies answers, applies on company site, "Mark as submitted"
  FE->>API: POST /applications/{id}/submitted (+ screenshot)
```

### J3: Outreach email (P2)
User opens application → "Draft outreach" → chooses recruiter contact (badge "email inferred, unverified") → reviews draft → "Create Gmail draft" (allowed) or "Send" → approval screen with exact email → approve → sent → audit + timeline entry.

### J4: Automation stop (P2)
Assisted auto-apply detects CAPTCHA → run ends `manual_action_required` → inbox item with reason, screenshot, prefilled answers and link → user completes manually.
