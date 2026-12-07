# ADR-0007: Tenant isolation: scoped repositories + Postgres RLS
**Status:** Accepted · **Date:** 2026-12-07

## Context
Strict per-user data isolation is required. Application-level filtering alone fails open on a single forgotten clause.

## Decision
- All user-owned tables carry `user_id`. Repositories require a `UserScope`.
- Postgres RLS policies use `current_setting('app.user_id')`, set with `SET LOCAL` per transaction. The app role has no `BYPASSRLS`. Migrations run as a separate owner role.
- Global tables (job_postings, companies, skills, job_requirements) are explicit and contain no personal data. User-private postings are flagged.
- A cross-tenant automated test suite is a required CI check.
- Exception (Phase 0): `users`, `sessions` and `user_identities` have no RLS because they must be read before the tenant is known (login, cookie lookup, Google sign-in). Only the identity module's repositories access them, always keyed by user id, token hash or (provider, subject). The runtime role has no DELETE on `users` or `sessions`. `rate_limit_counters` has no RLS either: its keys are hashes, it holds no personal data, and it is used by the identity service and the per-IP limiter.
- The audit log is readable per tenant. Writes go only through the `append_audit()` SECURITY DEFINER function, which refuses entries about another user.

## Alternatives
Schema-per-tenant or DB-per-tenant: stronger isolation but heavy operations at 1 000+ users. Unnecessary here.

## Consequences
+ Defence in depth against IDOR and query bugs.
− Every connection path (API, worker, scripts) must set the tenant context. Helper and tests enforce it.
