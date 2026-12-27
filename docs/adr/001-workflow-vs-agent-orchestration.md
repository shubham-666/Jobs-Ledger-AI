# ADR-001: Durable Workflow Orchestration vs. Agent Reasoning

## Status
Accepted

## Context
CareerPilot AI requires both long-running durable execution (crash recovery, human approval waits, exponential backoff, idempotency) and multi-step AI agent reasoning. Letting two orchestration systems manage retries and state independently causes split-brain bugs and duplicate external side effects.

## Decision
- **Durable Workflow Engine** (Temporal-compatible workflow/activity/checkpoint abstraction) is the **sole authority** for lifecycle state, scheduling, retries, dead-letter queues, human approval waits, and external side-effect execution.
- **Agent Reasoning Subgraphs** (LangGraph-compatible typed state graphs) are strictly pure/stateless decision subgraphs that produce structured, schema-validated recommendations without directly executing external side effects.

## Consequences
- Zero competing orchestration authorities.
- All external side effects are gated by workflow idempotency keys, central control-plane status, and approval payload hashes.
