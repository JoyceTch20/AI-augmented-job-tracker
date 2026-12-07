# ADR-0002: Agents as typed services; LangGraph only for interruptible workflows
**Status:** Accepted · **Date:** 2026-12-07

## Context
The brief asks for seven agents, LangGraph orchestration and deterministic logic for scoring, permissions, dedup and transitions. Most agent steps are deterministic, and only a few need an LLM.

## Decision
- Each agent is a module exposing `run(ctx, Input) -> AgentResult[Output]` with Pydantic contracts and a runtime-enforced tool allowlist.
- LLM calls are limited to extraction, normalisation fallback, writing and judging.
- LangGraph (with `langgraph-checkpoint-postgres`) is used for workflows that need checkpoints and human interrupts: `prepare_application`, `submit_application`, `outreach`.
- Batch pipelines (discovery, matching, extraction, embedding) are plain queue tasks.
- Graph nodes are thin and call application-layer use cases, so business logic never lives in graph code.

## Alternatives
- Everything as LLM agents with tool calling: rejected (cost, nondeterminism, injection surface).
- Temporal: stronger durability and versioning, but heavier infrastructure. It's the planned migration path if workflow volume or complexity grows.
- Hand-rolled state machine: viable, but HITL resume and checkpointing would be reinvented.

## Consequences
+ Predictable costs, testable logic, small LLM attack surface.
− Two execution styles (tasks vs graphs) to document.
− LangGraph version churn risk, contained in `orchestration/`.

## Implementation notes (Phase 0, as built)
- A workflow is a `WorkflowDefinition` compiled per call, with `thread_id = run_id`. Every node is wrapped to record `workflow_steps`.
- LangGraph re-runs the interrupted node on resume. A node that creates an approval must therefore be separate from the node that calls `interrupt()`; otherwise each resume would create a second approval. The demo workflow (`prepare → request_approval → await_decision → execute`) is the reference, and its tests assert exactly one approval and one execution.
- Resume is driven by governance: the decision commits, then a listener enqueues `resume_workflow`. Duplicate deliveries are harmless, because the approval's claim (approved → executing) succeeds once.
