# 0006. Durable, traceable runs: LangGraph and a job queue in the application's Postgres

- **Status:** Accepted, 2026-11-07 to 2026-11-16. Built, with a trace screen. Amended 2026-11-30 by the owner, and built 2026-11-30 (`d6eed3b`): the trace screen runs a replay when asked, and the installed desktop app runs one from its own command, with no Python or checkout needed. A real replay (it calls a model) and the command in an installed build are not yet tried by hand.

## Context

A document run takes minutes per page, has loops (repair, fallback) and branches, and can crash midway. The first version was a linear FastAPI background task: a restart lost the job, a failure started again from scratch, and a worker whose job had been taken over could still overwrite the new owner's result. A clinician who sees a wrong value, or a developer chasing a regression, needs to know what produced it, and cloud tracing services would see patient content.

## Decision

**The graph.** The pipeline is a LangGraph graph (`scripts/src/pipeline/graph.py`): open, transcribe (one page per visit), classify, parse (one part per visit), validate, repair, fallback, render, finish. Nodes live in one module and routing functions in another, small and pure, so each branch is unit-tested. Checkpoints use `langgraph-checkpoint-postgres` in a `langgraph` schema of the application's database, with the run id as the thread id, so a crashed run resumes from its last node. The checkpoint serializer allows only types reachable from the graph state.

**The job queue** (`scripts/src/document_jobs.py`): a `jobs` table (queued, running, done, failed, parked) with at most one open job per document. One worker thread per service process takes the oldest queued job, or one whose lease ran out, with `FOR UPDATE SKIP LOCKED`; one worker also keeps Ollama to one job at a time. A heartbeat renews a 5-minute lease every minute, and **every write is conditional on the claim** (`LostClaim` otherwise): the job's own writes, and the run's too (each step started, the record saved, the run ended, and since 2026-11-24 each checkpoint), which check the job row in the same transaction. A worker whose lease ran out without a renewal counts its claim as lost, and a worker that lost its claim leaves the run and its checkpoints to the one that took it over. Checkpoints are saved synchronously, so a finished node's is not written after a takeover; the new owner repeats a step that ended after it. A job claimed three times without finishing is parked. The patient summary keeps a simpler lock on its account row, with the claim's own timestamp as its token: its result and failure writes match on that timestamp, so a run that lost the claim writes nothing.

**The patient summary's claim has a heartbeat too** (`scripts/src/insights_service.py`, `SummaryHeartbeat`). A summary build claims its `patient_summaries` row by setting it `processing`, and its `updated_at` is the claim. A row left `processing` for 30 minutes is taken over. While a build runs, a heartbeat moves `updated_at` on every 60 seconds, but only while it still equals the run's claim. A build that takes longer (the overview on a slow CPU) is therefore not taken over while it is alive. The final write uses the latest claim and writes nothing once another run holds it.

**A summary left behind is rebuilt.** The refresh after a job isn't stored, so a process that stops between the two would leave the summary without the document. A worker with no job looks, at the start and at most once a minute, for a summary older than one of its finished or deleted documents, with no job open and no live build, and rebuilds it.

**Tracing in Postgres.** One wrapper (`traced`) writes every node attempt to `pipeline_steps` (node, attempt, page, status, model and role, prompt hash, input, output, tokens, findings, error) under a `pipeline_runs` row; it refuses to run outside a run, and a test checks every node is wrapped. Field names follow OpenTelemetry. Each model round trip is a `pipeline_model_calls` row (model and digest, options, status, tokens, timings, sizes; never prompt, reply or image). Totals are views. Every record item's provenance points at its step.

**Reproducible.** Each run records its git commit and whether the tree was dirty (`INTELLIDOCS_CODE_VERSION` where there is no checkout), a hash of the JSON schemas sent to the models, and a hash of the database's actual structure read from `pg_catalog`. Prompt texts are stored once per hash in `prompts`. `python -m pipeline.replay <step_id>` rebuilds a transcribe, classify, parse or repair call from the database, runs it on today's models and prints a diff; it writes nothing. A repair step stores, per part, the problem lines it sent and a hash of the previous reply (the reply itself stays on the step that produced it), so its conversation can be rebuilt and checked.

**The trace screen.** Clinicians open a document's full trace: every run, and for the one chosen each step's input, output, prompt text and findings with their messages. It is patient data, so it loads only when opened and each load is audited. Admins see the organisation's runs on pages of their own (`runs.read`) with no content: no document, patient, input, output or finding message, only how each step went and which checks failed it by validator, item and field. Both read views (`document_trace_*`, `org_pipeline_*`); the admin views are built on the clinician ones. Whether a step can be replayed is one SQL expression, and a test checks it agrees with `pipeline.replay` step by step. Until 2026-11-30 the screen never ran a replay, only showed the command, because a replay calls the models and was taken for an operator's check rather than part of reading a record.

**Replay from the app (2026-11-30).** The trace is where a reader asks why a value came out as it did, so the screen runs a replay when asked. Each replayable step has a **Replay** button for anyone who may open the trace. The API checks the permission and the organisation and writes an audit row (a replay shows document content), then asks the AI service to run it. The AI service runs the same code as the command, on the models configured now, and returns the comparison the command prints, which the screen shows beside the step. It still writes nothing to the database. A replay shares the worker's turn at the models: one runs at a time, it waits while a document is being read, and the screen says so, so a replay never slows a document down or runs two calls on Ollama at once. The command is still shown, to copy and run from a source checkout; the installed desktop app has the same as `intellidocs.exe replay <step_id>`, which runs the bundled AI service against the data folder's database, so no Python, packages or checkout are needed.

**Logs** are JSON lines with ids, statuses, counts and timings from an allowlist; exceptions are logged as type and stack without their message. LangSmith, a dependency of LangGraph, is forced off.

## Alternatives rejected

- **A hand-written state machine.** Checkpointing and resume would have to be built and tested from scratch.
- **A message broker or a separate checkpoint store.** Another service to run; Postgres already has row locks and transactions, and the scale is one document at a time.
- **Hosted tracing (LangSmith) or a self-hosted stack.** The first sends patient content off the machine; the second needs containers.
- **Hashing the schema file instead of the database.** Describes the file, not the database the run used.
- **The full prompt on every step.** The same text thousands of times; one row per hash is enough.
- **Running the replay command with the user's own Python** (2026-11-30). The installed app has no source checkout, its packages are pinned for Python 3.10, and the database's password is in the data folder's secrets; the bundled AI service already has all three.
- **A replay that runs beside the worker.** Two calls at once on a CPU slow both, and the document's run would take longer for a check nobody needed to wait on.

## Consequences

- A killed worker's job is taken over after its lease and finishes from its checkpoint; a test kills one mid-run and checks its late write is refused.
- Any value on screen traces to its step, model call, prompt text and code version. A repair with tools can't be replayed (each turn depends on what the tools returned), and neither can a repair that ran before repairs stored their problems.
- A replay costs as long as the step it repeats, minutes on a CPU, and its reply comes from today's model build, which may not be the one the run used; the comparison names both.
- Step rows hold content, so the database is a clinical store throughout; checkpoints are deleted when their run ends ([0008](0008-patient-data-protection.md)).

## What would change it

Several workers on several machines; central monitoring, through an OpenTelemetry exporter that sends only telemetry fields.
