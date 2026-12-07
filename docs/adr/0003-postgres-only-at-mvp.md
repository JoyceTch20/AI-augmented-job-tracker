# ADR-0003: Postgres for queue, checkpoints and cache at MVP (no Redis)
**Status:** Accepted · **Date:** 2026-12-07

## Context
The brief lists Redis for caching and async coordination. At MVP scale, Postgres can serve as queue (`SKIP LOCKED`), workflow checkpoint store, cache and rate-limit store.

## Decision
Use `procrastinate` (Postgres task queue) behind `TaskQueuePort`, LangGraph `PostgresSaver`, cache tables keyed by content hash, and Postgres-backed token buckets. Add Redis only on measured need: high-QPS rate limits, SSE pub/sub across many API replicas, or hot caches.

## Alternatives
Celery/arq/Dramatiq + Redis: mature, but one more stateful service to run, back up and secure.

## Consequences
+ One datastore: simpler local dev, backups and transactional enqueue (job + DB write atomic).
− Higher DB load. Monitor queue table bloat; partition and vacuum tuning may be needed.
− SSE fan-out uses `LISTEN/NOTIFY` (fine for a few API replicas).

## Implementation notes (Phase 0, as built)
- Queue: procrastinate (Postgres); the worker is `python -m careerpilot.worker`. LangGraph checkpoints use `AsyncPostgresSaver` in its own `langgraph` schema, created by migration 0002.
- **Deviation: enqueue is not atomic with the run insert.** procrastinate uses its own psycopg connection while the app uses SQLAlchemy/asyncpg, so a run is committed first, then enqueued. If enqueueing fails, the run stays `queued` and visible. A sweeper that re-enqueues stale queued runs is a follow-up. Sharing one connection for both would restore atomicity.
- **Deviation: SSE polls the `outbox_events` table every second** instead of `LISTEN/NOTIFY`. This is simpler, and correct across API replicas. Streams close after 5 minutes and browsers resume with `Last-Event-ID`. Switch to `LISTEN/NOTIFY` (as a wake-up signal, still reading the outbox) if polling load shows up.
