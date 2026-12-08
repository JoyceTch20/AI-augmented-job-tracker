# CareerPilot

AI-assisted, multi-agent job search platform: discovery, explainable matching, truthful tailored CVs and letters, application tracking. Every external action needs explicit user approval.

**Status:** architecture accepted; Phase 0 part A (foundations) implemented. See the [Phase 0 report](docs/phases/phase-0-report.md).

Start with [docs/00-architecture-review.md](docs/00-architecture-review.md). It lists the challenges to the original brief, the recommended MVP cut, and the decisions and questions needed before Phase 0.

| Doc | |
|---|---|
| [01 PRD](docs/01-prd.md) | Requirements, MVP vs future |
| [02 Architecture](docs/02-system-architecture.md) | Containers, modules, flows |
| [03 Agents](docs/03-agents.md) | Contracts, tools, orchestration |
| [04 Data model](docs/04-data-model.md) | ERD, provenance, state machine, retention |
| [05 API](docs/05-api.md) | REST endpoints, conventions |
| [06 Security](docs/06-security.md) | AuthZ service, approvals, injection, sandboxing |
| [07 Frontend](docs/07-frontend.md) | Pages, journeys |
| [08 Risks](docs/08-risks.md) | Risk register, spikes |
| [09 Roadmap](docs/09-roadmap.md) | Phases 0–9 |
| [10 Repo structure](docs/10-repo-structure.md) | Monorepo layout |
| [ADRs](docs/adr/README.md) | Decisions 0001–0007 |

## Development

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22+ with pnpm, and either Docker or a local PostgreSQL 16.

With Docker:

```bash
cp .env.example .env   # then set the three passwords
make up                # postgres, migrations, api :8000, worker, clamav, web :3000, mailpit :8025
```

Without Docker (existing PostgreSQL): create the database and roles as in `infra/postgres/init-roles.sh`, then:

```bash
cd apps/api && uv sync && uv run alembic upgrade head
uv run uvicorn careerpilot.main:create_app --factory --port 8000
uv run python -m careerpilot.worker   # second terminal: runs workflow and document jobs
pnpm install && pnpm web:dev
```

Sign in with Google (optional): create an OAuth client of type "Web application" in Google Cloud, add the redirect URI `http://localhost:3000/api/v1/auth/google/callback`, and set `CP_GOOGLE_CLIENT_ID` and `CP_GOOGLE_CLIENT_SECRET`. Without them the button is hidden and the endpoints answer 404.

Gmail (optional, [ADR-0017](docs/adr/0017-gmail-and-outreach-drafts.md)): with the same client, enable the Gmail API, add the redirect URI `http://localhost:3000/api/v1/integrations/gmail/callback`, add your Google account as a test user (`gmail.compose` is a restricted scope), and set `CP_TOKEN_KEYS` to `k1:<32 random bytes, base64>`. Without them, outreach messages can still be copied, opened in your mail app or downloaded as `.eml`; nothing is ever sent without your approval of the exact email.

Uploads are stored under `CP_STORAGE_DIR` (default `apps/api/var/storage`, git-ignored). They are scanned by ClamAV when `CP_CLAMAV_HOST` points at a `clamd` (Compose runs one). Without it, development marks uploads "not virus-scanned" and production refuses to start.

AI extraction from CVs (optional): set `CP_ANTHROPIC_API_KEY` in `apps/api/.env` (from the Claude Console) and restart the API and the worker. Without it the feature is off and the app says so. Each user must agree to the AI notice first, and spending is capped per user per month (`CP_LLM_MONTHLY_BUDGET_USD`, default $5). See [ADR-0011](docs/adr/0011-ai-cv-extraction.md).

Tests: backend integration tests need a PostgreSQL superuser DSN (each run creates and drops a throwaway database):

```bash
cd apps/api && CP_TEST_ADMIN_DSN=postgresql://postgres:postgres@localhost:5432/postgres uv run pytest
```

API docs (non-production): http://localhost:8000/api/docs
