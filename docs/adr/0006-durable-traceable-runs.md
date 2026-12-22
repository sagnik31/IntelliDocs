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

## Rationale

**What made it hard.** The work is slow, and failure is normal. A document can take many minutes, so a laptop that sleeps or an app that closes will often interrupt one. Restarting from page one wastes most of that time. Resuming brings a harder problem: two workers can each believe they own the same document.

**Why the strongest alternative lost.** The pipeline branches and loops (repair, then fallback, then a person), so a straight list of tasks didn't fit. Three designs were weighed:

- *A hand-written state machine* would be a small amount of code to start with. The cost is in saving and restoring state correctly at every step, which is exactly what LangGraph's Postgres checkpointer provides.
- *A message broker* would solve queueing by adding a service to install and keep running on a personal computer. One document is processed at a time, so Postgres row locks are enough.
- *A hosted tracing service* would receive the documents.

Workflow engines were not evaluated. The objection to a broker applies to one such as Temporal, which is a server to run beside the app. With many workers on several machines, an engine of that kind would be the first thing to compare.

LangGraph is used for its graph and its checkpoints only. The queue, the leases, the traces and the replay are the app's own code, so replacing the library would leave most of the system alone.

**The evidence.** This rests on tests, not on an eval. One crashes a worker mid-run, lets the next resume from the checkpoint, and confirms that the first worker's late write is refused. The original design, a background task in the web process, lost the job on every restart.

**What changed along the way.** At first, only the job's own writes checked the lease, not the run's. A worker that had lost its job could keep going: it added steps to the run, could overwrite the record, and deleted the checkpoints the new owner was resuming from. The lease was correct and the writes around it were not. That is why rule 3 says *every* write, and why the check sits in the same transaction as the write. A check made just before it would leave a gap for the job to change hands.

Replay also moved. It began as a command for developers, because it calls a model. It became a button on the trace screen, since that is where a reader asks why a value came out as it did.

**What it gives up.** Postgres now holds the queue, the checkpoints, the traces and the records, so one database is the single point of failure and all of it is sensitive. A step that was running when a worker died is repeated, so resuming is per step, not per token. And one worker means documents wait in line, which suits one person's computer and not a busy office.

More: [runs, traces and replay](../how-it-works.md#runs-traces-and-replay), [design notes](../how-it-works.md#design-notes), [metrics](../api.md).
