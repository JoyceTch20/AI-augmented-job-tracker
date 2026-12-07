# ADR-0001: Modular monolith with Clean Architecture modules
**Status:** Accepted · **Date:** 2026-12-07

## Context
Seven agents plus supporting domains, built by a small team, MVP scale ≈ 1 000 users. Microservices would multiply deployment, observability and consistency work.

## Decision
One Python codebase (`careerpilot`) deployed as two processes (API, worker) plus two isolated sandboxes (LaTeX, browser). It's split into bounded-context modules with `domain/application/infrastructure/api` layers. Boundaries are enforced with `import-linter`.

## Alternatives
- Microservices per agent: rejected (premature, distributed transactions, ops cost).
- Unstructured monolith: rejected (the brief explicitly forbids monolithic files; boundaries matter for later extraction).

## Consequences
+ Simple deploys, transactional consistency, fast refactoring.
+ Any module can be extracted later along its port interfaces.
− Boundary discipline relies on tooling and review.
