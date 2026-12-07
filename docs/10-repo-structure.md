# 10 — Initial Repository Structure

Monorepo. Python managed by `uv` (workspace), JS by `pnpm` (workspace). Each backend module follows `domain / application / infrastructure / api`.

```text
careerpilot/
├── README.md
├── .env.example                  # every variable documented; no real values
├── .gitignore  .pre-commit-config.yaml  .editorconfig
├── docker-compose.yml            # postgres(pgvector), minio, clamav, mailpit, api, worker, web, latex-sandbox
├── docker-compose.override.yml   # dev mounts, hot reload
├── Makefile                      # make up / test / lint / migrate / openapi / gen-client
├── .github/
│   └── workflows/
│       ├── ci.yml                # lint, typecheck, unit, integration, cross-tenant, openapi drift, e2e (smoke)
│       └── security.yml          # gitleaks, pip-audit, pnpm audit, trivy, codeql
├── docs/
│   ├── 00-architecture-review.md … 10-repo-structure.md
│   ├── adr/                      # 0001-modular-monolith.md, …
│   └── runbooks/                 # (later) backups, key rotation, incident
├── apps/
│   ├── api/                      # Python package: careerpilot
│   │   ├── pyproject.toml
│   │   ├── alembic.ini
│   │   ├── migrations/
│   │   ├── src/careerpilot/
│   │   │   ├── main.py           # FastAPI app factory
│   │   │   ├── worker.py         # procrastinate worker + LangGraph runtime entrypoint
│   │   │   ├── settings.py
│   │   │   ├── shared/           # ids, clock, errors, result types, logging, db session, RLS, outbox
│   │   │   ├── identity/
│   │   │   │   ├── domain/  application/  infrastructure/  api/
│   │   │   ├── profile/          # incl. provenance, fact_revisions, suggestions
│   │   │   ├── documents/
│   │   │   ├── knowledge/        # embeddings, retrieval
│   │   │   ├── jobs/
│   │   │   │   └── infrastructure/connectors/
│   │   │   │       ├── base.py   # JobSourceConnector protocol
│   │   │   │       ├── user_url.py  france_travail.py  adzuna.py
│   │   │   │       └── ats/greenhouse.py  lever.py  ashby.py
│   │   │   ├── matching/
│   │   │   │   └── domain/scoring.py      # pure, deterministic
│   │   │   ├── builder/
│   │   │   │   ├── domain/cv_content.py   # Pydantic CvContent
│   │   │   │   ├── templates/             # jinja-latex system templates
│   │   │   │   └── infrastructure/latex_client.py
│   │   │   ├── applications/
│   │   │   │   └── domain/state_machine.py
│   │   │   ├── integrations/     # oauth, token crypto
│   │   │   ├── governance/       # authorization, approvals, audit, quality gates, budgets
│   │   │   │   └── quality/      # QualityComplianceAgent gates
│   │   │   ├── agents/           # agent façades: discovery, matching, builder, application, people, outreach
│   │   │   ├── orchestration/    # LangGraph graphs, run tracking, SSE events
│   │   │   └── llm/              # LLMPort, EmbeddingPort, providers, prompt templates (versioned)
│   │   └── tests/
│   │       ├── unit/             # mirrors src; LLM mocked with recorded fixtures
│   │       ├── integration/      # real Postgres (testcontainers or CI service)
│   │       ├── security/         # cross-tenant, authorization matrix, injection corpus
│   │       ├── golden/           # matching + truthfulness golden sets
│   │       └── fixtures/         # sample CVs, job posts, recorded connector responses
│   └── web/                      # Next.js
│       ├── package.json  next.config.ts  tailwind.config.ts
│       ├── src/
│       │   ├── app/              # (auth), onboarding, (app)/dashboard, jobs, applications, approvals, …
│       │   ├── components/ui/    # shadcn/ui primitives (owned)
│       │   ├── components/       # domain components: MatchBreakdown, ApprovalPreview, …
│       │   ├── lib/api/          # generated client (do not edit) + query hooks
│       │   ├── lib/sse.ts
│       │   └── i18n/             # fr.json, en.json
│       └── e2e/                  # Playwright E2E journeys
├── services/
│   ├── latex-sandbox/            # tiny HTTP wrapper around Tectonic; Dockerfile with pre-cached bundle
│   └── browser-sandbox/          # (P2) Playwright action server
└── packages/
    └── api-contract/             # exported openapi.json (committed; CI drift check)
```

### Conventions
- Python: `ruff` (lint + format), `mypy --strict` for `domain` and `application`, `import-linter` contracts for module boundaries.
- Naming: snake_case DB, plural tables; Pydantic models `XxxIn` / `XxxOut` at the API edge, domain models without suffix.
- Prompts live in versioned files (`llm/prompts/<purpose>/v1.md`) with tests; the version is recorded in `llm_calls.purpose`.
- Commits: Conventional Commits. Branches: `feat/…`, `fix/…`. PRs require green CI.
