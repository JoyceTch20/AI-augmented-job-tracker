# Phase 0 report: Foundations

> Date: 2026-12-07 · Status: **parts A and B done; exit criterion met.** Open items are listed at the end.

The roadmap's Phase 0 was large, so I split it in two. Part A is the security baseline that
everything else builds on. Part B adds the workflow runtime (queue, LangGraph, live events),
Google sign-in and auth hardening. Part B is described after part A's verification section.

## Defaults used for the open questions
No answers had been given yet, so the defaults from `00-architecture-review.md` §3 apply:
France first with FR/EN documents, you plus a closed beta, Docker Compose on a single host,
Claude as LLM provider. None of these affect Phase 0 code. They become relevant in Phase 1.

## What was built

### Backend (`apps/api`)
| Area | What exists | Where |
|---|---|---|
| App skeleton | FastAPI factory, env-based settings, composition root, structured JSON logs with secret redaction, request id, security headers, RFC 9457 errors | `main.py`, `bootstrap.py`, `settings.py`, `shared/` |
| Database | Async SQLAlchemy, Alembic migration `0001`, UUIDv7 ids, tenant-scoped transactions (`SET LOCAL app.user_id`) | `shared/infrastructure/db.py`, `migrations/` |
| Tenant isolation | Postgres row-level security on all tenant tables; the runtime role is not superuser, not owner, has no `BYPASSRLS` | migration `0001` |
| Identity | Register, login, logout, `/me`; argon2id; opaque session tokens stored hashed; 14-day sliding / 30-day absolute expiry; httpOnly + Secure + SameSite=Lax cookie; CSRF synchronizer token bound to the session; timing-equalised login for unknown emails | `identity/` |
| AuthorizationService | Action registry (code, not data) with read/draft/write/send levels; pure `decide()` function; send-level actions can never be auto-allowed (enforced in three places: registry invariant, policy validation, decision) | `governance/domain/` |
| Approvals | Payload hashed (canonical JSON + SHA-256); the client must echo the hash it displayed; single decision; at-most-once execution through an atomic claim; tampered payloads refused | `governance/domain/approvals.py`, `governance/application/services.py` |
| Audit log | Append-only (runtime role has SELECT only, writes go through a `SECURITY DEFINER` function), hash-chained, tenant cannot write entries about another user; `audit_chain_first_break()` detects tampering | migration `0001` |
| Permissions API | `GET /settings/permissions`, `PUT /settings/permissions/{action}` | `governance/api/router.py` |
| Approvals API | `GET /approvals`, `GET /approvals/{id}`, `POST /approvals/{id}/decision` | same |
| Audit API | `GET /me/audit` | same |
| Contract | OpenAPI exported to `packages/api-contract/openapi.json` | `scripts/export_openapi.py` |

### Web (`apps/web`)
Next.js 16 App Router, TypeScript strict, Tailwind 4, TanStack Query, generated typed client
(`openapi-typescript` + `openapi-fetch`).
- **BFF proxy** `app/api/[...path]/route.ts`: forwards only `/api/v1/*` with a header allowlist, so cookies stay first-party. Traversal is rejected.
- Pages: login, register, dashboard (action inbox + upcoming phases), approvals (exact payload, fingerprint, two-step approve), permissions matrix (the "allow" option is disabled for send-level actions), activity log.
- Small owned UI primitives in `components/ui` (shadcn-style). I didn't run the shadcn CLI.

### Infrastructure
`docker-compose.yml` (postgres+pgvector, one-shot migrate, api, web, mailpit), Dockerfiles
(non-root, multi-stage), Postgres init script creating owner and runtime roles, GitHub Actions
`ci.yml` (lint, types, module boundaries, tests against real Postgres, contract drift, build,
image scan) and `security.yml` (gitleaks, pip-audit, pnpm audit), pre-commit, Makefile.

## Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests: 58 unit + 16 integration/security, against PostgreSQL 16 with the runtime role subject to RLS | **74 passed** |
| `ruff` lint + format, `mypy --strict` (47 files), `import-linter` (4 contracts) | clean |
| OpenAPI contract drift | none |
| Web: `tsc`, `eslint --max-warnings 0`, `vitest` (7 tests), `next build` | clean, all 9 routes build |
| Manual end-to-end in a browser (API + web + Postgres running locally) | register → dashboard → approve a request (CSRF through the proxy) → change a permission → activity log shows all four events |

Security properties covered by tests include: cross-tenant 404s on every approval endpoint,
RLS blocks reads and writes with no tenant context or another tenant's context, the runtime
role cannot UPDATE/DELETE/INSERT the audit log, audit tampering is detected, approval hash
mismatch is refused, approvals execute exactly once with the exact payload, a tampered payload
is refused, a revoked session cookie can't be replayed, and a CSRF token from another session is refused.

### Not verified
- **Docker images, Compose stack and GitHub Actions workflows have not been run.** Docker isn't installed on this machine and the repo isn't on GitHub yet. Expect possible small fixes on the first CI run.
- Local verification used a pip-packaged PostgreSQL 16.2 (with pgvector) and Node 24 instead of Docker.

## Deviations from the documents (and why)
1. **Identity tables are outside RLS.** `users` and `sessions` must be readable before the tenant is known (login, cookie lookup). Only the identity module touches them. Recorded in ADR-0007.
2. **Caps and gates are checked before asking for approval**, not only on the allow path, so the user is never asked to approve something that would be refused. `06-security.md` flowchart updated.
3. **Permission level is derived from the action registry**, not stored per policy row. That avoids two sources of truth.
4. **Compose only contains Phase 0 services.** MinIO, ClamAV and the LaTeX sandbox are added in the phase that first uses them.
5. **ESLint pinned to 9.** `eslint-config-next` 16.5 doesn't support ESLint 10 yet.
6. **UI strings are English only for now.** `next-intl` (FR/EN) comes with the onboarding work in Phase 1.

## Part B

### What was built
| Area | What exists | Where |
|---|---|---|
| Workflow runtime | procrastinate queue on Postgres, separate worker process; LangGraph with `AsyncPostgresSaver` (own `langgraph` schema); `workflow_runs` / `workflow_steps` with RLS; status transitions checked in the domain; cancel | `orchestration/`, migration `0002`, `worker.py` |
| Exit criterion | `demo_approval` workflow: prepares a payload, creates an approval, **pauses**, and **resumes** when the user decides. It executes exactly once on approve, never on reject, and survives duplicate resume deliveries | `orchestration/infrastructure/workflows/demo_approval.py` |
| Live events | `outbox_events` (RLS) written in the same transaction as each status change; `GET /events/stream` (SSE, resumable with `Last-Event-ID`, heartbeats, 5-minute streams); `GET /activity` | `orchestration/api/router.py` |
| Google sign-in | OIDC code flow + PKCE + state + nonce, full ID-token verification, no linking by email, unverified emails refused, `__Host-` flow cookie, no open redirect; disabled until configured ([ADR-0008](../adr/0008-sign-in-with-google.md)) | `identity/infrastructure/google.py`, `identity/api/router.py`, migration `0004` |
| Brute force | Per-email lockout (5 failures / 15 min, for any email, so it reveals nothing about which accounts exist) and per-IP limits on login, register and re-auth; `429` + `Retry-After` | `identity/application/services.py`, `shared/api/rate_limit.py`, migration `0003` |
| Re-auth and sessions | `POST /auth/reauth` (password) or Google re-auth; required to set "allow" and to sign out other sessions; list / revoke one / revoke all others | `identity/`, `governance/api/router.py` |
| Web | Server-side redirects in `proxy.ts` (signed-out → `/login?next=…`, signed-in away from login); live indicator and run list fed by SSE; demo workflow panel on the dashboard; re-auth dialog that retries the action; sessions page; "Continue with Google" when enabled; BFF forwards `Last-Event-ID` and `X-Forwarded-For`, and closes upstream streams when the tab closes | `apps/web/src/` |
| Compose | `worker` service; `api` and `worker` no longer receive the DB owner credentials; internal network whose range is the only one trusted for `X-Forwarded-For` | `docker-compose.yml` |

### Verification (what was actually run)
| Check | Result |
|---|---|
| Backend tests against PostgreSQL 16, runtime role subject to RLS: 83 unit, 35 integration, 9 security | **127 passed** |
| `ruff` lint + format, `mypy --strict` (68 files), `import-linter` (6 contracts), `uv lock --check` | clean |
| OpenAPI contract and generated TypeScript types drift | none |
| Web: `tsc`, `eslint --max-warnings 0`, `vitest` (24 tests), `next build` | clean, 10 routes + proxy |
| Mutation check: disabling the `state` comparison or the return-path rule | the Google tests fail as they should |
| Manual, in a browser against API + worker + web + Postgres | start the demo task → it reaches "waiting for you" live → approve → "done", with no page reload. Set a permission to "allow" → re-auth dialog; a wrong password is refused, the right one retries the change. Sessions: a second device listed, "sign out all others" works within the re-auth window. Signed out: `/settings/sessions` redirects to `/login?next=…`, and signing in returns there. With a dummy client id, `/auth/google/start` redirects to Google with PKCE S256 and sets the `__Host-` cookie |

Security properties added by part B's tests include:
- runs are invisible across tenants;
- a login lockout looks the same for unknown and known emails, and success resets it;
- one user cannot revoke another user's session;
- a Google identity cannot take over a password account by email;
- login CSRF (the attacker's callback in the victim's browser) is refused;
- callbacks cannot be replayed;
- re-auth with a different Google account, or a stale login, is refused;
- forged, expired, wrong-audience, wrong-issuer, wrong-nonce and unknown-key ID tokens are rejected (tokens signed locally, real verification code).

### Not verified
- **Real Google.** No OAuth client id is configured. The flow is tested against a fake provider and the verifier against locally signed tokens, but not against Google itself. To try it, set `CP_GOOGLE_CLIENT_ID` and `CP_GOOGLE_CLIENT_SECRET` (README).
- **Docker / Compose / GitHub Actions** still haven't run (no Docker here, the repo isn't on GitHub). Every CI step was run locally with the same commands, and the Compose file parses, but `docker compose config` and the image builds are untested.

### Deviations (part B)
7. **Enqueue is not atomic with the run insert** (ADR-0003 says it would be): procrastinate and SQLAlchemy use different connections. A run whose enqueue fails stays `queued`; a re-enqueue sweeper is a follow-up.
8. **SSE polls the outbox every second** instead of `LISTEN/NOTIFY`. This is simpler and multi-replica safe (ADR-0003 note).
9. **The web proxy check is optimistic** (cookie present). The API still authenticates every call; an expired cookie lands on the page and the client redirects after the 401.

## Still open from Phase 0
- [ ] **Google OAuth client id and secret** (from you) to try Google sign-in for real
- [ ] First run on GitHub (CI, security scan, image builds) and any fixes it needs
- [ ] OpenTelemetry tracing: not done. The request id is in every log line and the audit log; tracing comes with the first LLM calls in Phase 1, when spans have something to explain
- [ ] Breached-password check (HIBP k-anonymity), email verification, password reset: need the mail adapter (Mailpit locally)
- [ ] Linking Google to an existing password account from settings (after re-auth)
- [ ] Re-enqueue sweeper for runs stuck in `queued`
- [ ] `__Host-` prefix for the session cookies

## How to run locally
See the README "Development" section.
