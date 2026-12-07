# ADR-0006: Assisted apply before form automation; no third-party credentials
**Status:** Accepted · **Date:** 2026-12-07

## Context
FR-05 asks for form detection, filling and submission with hard stops and explicit approval. Forms vary widely, and server-side automation with users' site credentials is a major security and ToS liability.

## Decision
- MVP: the Application Package (documents, prepared answers, checklist, link) and manual "mark as submitted" with evidence.
- P2: Playwright automation only on allowlisted ATS public forms (no login). Hard-coded stop conditions. Submission only via an approval bound to the field payload hash and a screenshot.
- The platform never stores passwords for job sites.
- Future option: a browser extension that fills forms in the user's own session.

## Consequences
+ Value delivered early with near-zero risk; automation is built on observed needs.
− Less "magic" in the MVP. Manual submission stays one click per application.
