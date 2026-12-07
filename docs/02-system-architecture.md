# 02 — System Architecture

> Status: Draft · Related ADRs: 0001–0007

## 1. Architectural style
- **Modular monolith** in Python for the backend: one deployable API plus one worker image, split internally into bounded modules with enforced import rules (`import-linter`). Microservices would add network and ops cost with no benefit at this scale. Module boundaries make a later split possible. **[ADR-0001]**
- **Clean Architecture** inside each module: `domain` (entities, value objects, pure rules) ← `application` (use cases, ports) ← `infrastructure` (adapters: SQLAlchemy, HTTP connectors, LLM, Gmail, Tectonic) ← `api` (FastAPI routers). Dependencies point inward.
- **Workflows** (multi-step, interruptible, with human approvals) run in **LangGraph** graphs inside the worker, with Postgres checkpointing.
- **Everything external goes through a port**: `LLMPort`, `EmbeddingPort`, `JobSourceConnector`, `EmailProviderPort`, `BrowserAutomationPort`, `DocumentCompilerPort`, `ObjectStoragePort`, `TaskQueuePort`, `SecretVaultPort`.

## 2. Context diagram

```mermaid
flowchart LR
  user([Job seeker]) -->|HTTPS| web[Next.js Web App]
  web -->|REST + SSE, cookie session| api[FastAPI API]
  api --> pg[(PostgreSQL + pgvector)]
  api --> obj[(Object storage<br/>S3-compatible / local)]
  worker[Worker<br/>queue + LangGraph] --> pg
  worker --> obj
  worker --> llm[[LLM provider<br/>Claude by default]]
  worker --> ft[[France Travail API]]
  worker --> ats[[ATS public boards<br/>Greenhouse/Lever/Ashby]]
  worker --> adz[[Adzuna API]]
  worker --> gmail[[Gmail API<br/>P2]]
  worker --> tex[Tectonic sandbox]
  worker --> pw[Playwright sandbox<br/>P2]
```

## 3. Container view

```mermaid
flowchart TB
  subgraph Client
    B[Browser]
  end
  subgraph Edge
    RP[Reverse proxy<br/>Caddy/Traefik · TLS · rate limit]
  end
  subgraph App
    FE[web: Next.js<br/>App Router, BFF for cookies]
    API[api: FastAPI<br/>auth · REST · SSE]
    WK[worker: procrastinate<br/>tasks + LangGraph runtime]
    SCH["scheduler: periodic jobs<br/>procrastinate periodic tasks"]
    TEX[latex-sandbox<br/>Tectonic, no network]
    PWB[browser-sandbox<br/>Playwright · P2]
  end
  subgraph Data
    PG[(PostgreSQL 16<br/>pgvector · RLS<br/>queue · checkpoints)]
    S3[(Object storage<br/>MinIO local / S3 prod)]
  end
  B --> RP --> FE --> API
  API --> PG
  API --> S3
  WK --> PG
  WK --> S3
  WK --> TEX
  WK --> PWB
  SCH --> PG
```

Notes:
- **API and worker share the same codebase and image**, with different entrypoints.
- **Tectonic and Playwright run in separate containers** with no access to the database or secrets. The worker sends them inputs and gets artefacts back over an internal HTTP API. A compromise of the LaTeX/browser sandbox then yields nothing.
- **Redis is intentionally absent at MVP** [ADR-0003]. Queue, checkpoints and rate counters live in Postgres.

## 4. Backend module map (bounded contexts)

| Module | Responsibility | Owns tables |
|---|---|---|
| `identity` | Users, sessions, OAuth sign-in, roles | users, sessions, oauth_identities |
| `profile` | Profile & preferences, professional knowledge, provenance | profiles, experiences, … |
| `documents` | Uploads, storage, versioning, scanning, text extraction | documents, document_versions |
| `knowledge` | Embeddings and semantic retrieval | knowledge_chunks |
| `jobs` | Connectors, postings, dedup, user_jobs | job_sources, job_postings, job_sightings, user_jobs |
| `matching` | Requirement extraction, scoring, explanations | match_results, scoring_configs |
| `builder` | CvContent, templates, tailoring, compilation, validation | cv_templates, generated_documents |
| `applications` | Tracking, state machine, application packages, (P2) automation | applications, application_events, interviews |
| `contacts` (P2) | People intelligence | companies, contacts, contact_emails |
| `outreach` (P2) | Message drafting, email drafts/sending | outreach_messages |
| `integrations` | OAuth connections, encrypted tokens, health | integrations |
| `governance` | AuthorizationService, approvals, audit, compliance gates, usage budgets | permission_policies, approval_requests, audit_log, llm_calls |
| `orchestration` | LangGraph graphs, workflow runs, activity feed | workflow_runs, workflow_steps |
| `shared` | Kernel: ids, clock, errors, result types, logging, config | — |

Import rules: modules talk to each other **only via their `application` layer public interfaces** (or domain events). `governance` may be imported by anyone. `orchestration` composes use cases from other modules and contains no business logic of its own.

## 5. Key runtime flows

### 5.1 Discovery → matching (scheduled)
```mermaid
sequenceDiagram
  autonumber
  participant S as Scheduler
  participant W as Worker
  participant D as JobDiscovery
  participant C as Connectors
  participant M as JobMatching
  participant DB as Postgres
  S->>W: enqueue discover(user_id) daily
  W->>D: run(DiscoveryInput)
  D->>DB: load preferences
  D->>D: build queries (deterministic)
  D->>C: search(query) per enabled connector (rate-limited)
  C-->>D: RawJob[]
  D->>D: quarantined LLM extraction → JobPostingDraft (schema-validated)
  D->>D: normalise + fingerprint + dedup
  D->>DB: upsert job_postings, insert sightings, user_jobs(status=discovered)
  D-->>W: DiscoveryResult(new_ids)
  W->>M: match(user_id, new_ids)
  M->>DB: match_results, user_jobs.status=analyzed
```

### 5.2 Application preparation workflow (LangGraph, interruptible)
```mermaid
stateDiagram-v2
  [*] --> LoadContext
  LoadContext --> SelectFacts
  SelectFacts --> DraftCv
  DraftCv --> DraftLetter
  DraftLetter --> ValidateFacts
  ValidateFacts --> RepairDrafts: violations (max 2 retries)
  RepairDrafts --> ValidateFacts
  ValidateFacts --> Compile: ok
  Compile --> CheckPdf
  CheckPdf --> Compile: overflow → shorten (max 2)
  CheckPdf --> AwaitUserReview: ok
  AwaitUserReview --> SelectFacts: user requests changes
  AwaitUserReview --> BuildPackage: user approves documents
  BuildPackage --> AwaitSubmission
  AwaitSubmission --> [*]: user marks submitted / (P2) approved auto-submit
  ValidateFacts --> Failed: retries exhausted
  Failed --> [*]
```
`AwaitUserReview` and `AwaitSubmission` are LangGraph `interrupt()` points. State is checkpointed in Postgres, so the user can come back days later.

## 6. Cross-cutting concerns
| Concern | Approach |
|---|---|
| Configuration | `pydantic-settings`, env vars only, `.env.example` committed, secrets never committed |
| Logging | `structlog` JSON; context vars: `request_id`, `user_id` (hashed in logs), `run_id`, `agent` |
| Tracing | OpenTelemetry (FastAPI, SQLAlchemy, httpx instrumentation) |
| Errors | Domain errors → typed API problem responses (RFC 9457) |
| Retries | `tenacity` in adapters (idempotent calls only); workflow-level retries in orchestrator with max attempts and backoff |
| Timeouts | Every external call has an explicit timeout; workflow step deadlines |
| Idempotency | Tasks carry idempotency keys; external actions keyed by `approval_request_id` |
| Rate limiting | Per-connector token bucket (Postgres-backed), per-user API limits at the proxy and in the app |
| LLM cost | Every call logged in `llm_calls` (model, tokens, cost, purpose, run_id); per-user budget check before call |
| Caching | Extraction results cached by content hash (same job text → same extraction) |
| Events | In-process domain events plus an outbox table for the activity feed / SSE |

## 7. Technology choices (with alternatives)
| Need | Choice | Alternatives considered | Reason |
|---|---|---|---|
| API | FastAPI + Pydantic v2 | Django/DRF | Typed contracts and async; brief-mandated |
| ORM / migrations | SQLAlchemy 2 (async) + Alembic | SQLModel | Mature, explicit |
| Queue | procrastinate (Postgres) | Celery+Redis, arq, Dramatiq | No extra infra [ADR-0003] |
| Workflows | LangGraph + PostgresSaver | Temporal, hand-rolled state machine | Native HITL interrupt; Temporal is better long-term but heavier [ADR-0002] |
| LLM | Anthropic Claude via `LLMPort` | OpenAI, Mistral (EU hosting) | Quality of structured output; swappable |
| Embeddings | Provider via `EmbeddingPort` (e.g. Voyage or a local `bge-m3` for FR/EN) | OpenAI embeddings | Multilingual quality; local option for privacy |
| LaTeX | Tectonic | latexmk + TeX Live | Single binary, reproducible, no shell-escape by default |
| Storage | S3 API (MinIO locally) | Local FS | Same code dev/prod |
| Frontend | Next.js (App Router) + TS + Tailwind + shadcn/ui + TanStack Query | Remix, Vite SPA | Brief-mandated; shadcn = owned components |
| Auth | Backend sessions (argon2id) + Google OIDC via Authlib | Auth.js, Keycloak, Clerk | Single source of auth; no third party holding user data |
