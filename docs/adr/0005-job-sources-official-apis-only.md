# ADR-0005: Job sources limited to official APIs, ATS boards and user URLs
**Status:** Accepted · **Date:** 2026-12-07

## Context
LinkedIn, Indeed, APEC and Welcome to the Jungle don't offer permitted programmatic search to this kind of application, and their terms prohibit scraping. The brief says to never bypass access restrictions.

## Decision
MVP connectors: user-provided URL (single fetch on the user's behalf), France Travail Offres d'emploi API, Adzuna API, and public ATS job-board APIs (Greenhouse, Lever, Ashby; more later). Restricted boards are covered via user-pasted URLs and (P2) job-alert emails the user receives. Each source has a `tos_reviewed_at` record. A connector can be disabled centrally.

## Alternatives
Scraping restricted boards (rejected: ToS/legal, account-ban risk, brittleness); paid aggregators (possible later behind the same interface).

## Consequences
+ Legally sound, stable APIs, high-quality structured data from ATS.
− Lower coverage of some boards. Must be validated early (Spike S1) and communicated in the UI.
