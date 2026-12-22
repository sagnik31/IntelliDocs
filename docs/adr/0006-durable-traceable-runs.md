# 0006. Every run survives a crash and can be traced, using only the app's own Postgres

Accepted 2026-11-07.

## Context

A document takes minutes a page, loops through repair and fallback, and can crash midway. In the first version a restart lost the job, and a worker that had lost its job could still overwrite the new owner's result. Someone who sees a wrong value needs to know what produced it, and a hosted tracing service would see the document.

## Decision

1. **The pipeline is a LangGraph graph.** Its steps and its routing rules are small, separate functions. Checkpoints live in the app's Postgres, so a crashed run continues from its last finished step.
2. **A job queue in the same database.** One worker takes one document at a time under a lease that a heartbeat renews. A job that keeps killing its worker is set aside.
3. **Every write checks the claim.** In the same transaction, it confirms the worker still holds the job. A worker that lost it can write nothing.
4. **A stop is final.** Once a person's stop is stored, the worker writes nothing more and cuts off the model call in flight. That doesn't count as a model failure.
5. **Every step is stored:** its input, output, prompt, model, timing and code version. Every value on screen points at the step that made it.
6. **Replay.** A stored model step can be run again on today's models and compared with the original. It writes nothing, and waits its turn behind documents.
7. **Telemetry carries no content.** One OpenTelemetry trace covers the API, the queue, the run and its model calls, with ids, counts and timings only. It never leaves the machine.

## Alternatives rejected

- **A hand-written state machine.** Checkpoints and resuming would have to be built and tested from scratch.
- **A message broker, or a separate checkpoint store.** Another service to run, when Postgres already has locks and transactions.
- **LangSmith, or a self-hosted tracing stack.** The first sees the documents. The second needs containers, and has no login, organisation scope or audit.
- **Replay beside the worker.** Two model calls at once slow both on a CPU.

## Consequences

- A killed worker's job is finished by the next one, and its late writes are refused. A test does exactly this.
- Any value can be traced to its page, prompt, model and code version.
- Steps hold document content, so the database is protected as a store of case data.
- A repair that used tools can't be replayed, since each turn depends on what a tool returned.
- **Revisit when** several workers on several machines are needed, or monitoring has to be central.

More: [runs, traces and replay](../how-it-works.md#runs-traces-and-replay), [design notes](../how-it-works.md#design-notes), [metrics](../api.md).
