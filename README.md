# IntelliDocs

[![CI](https://github.com/sagnik31/IntelliDocs/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/sagnik31/IntelliDocs/actions/workflows/ci.yml)

**Agentic document AI where models read and code decides.** You upload lab reports, prescriptions, tax invoices and receipts with no sorting first. A LangGraph workflow works out what each one is, reads it with a 4B vision-language model running on [Ollama](https://ollama.com), checks every value in code, files it under the patient or vendor printed on it, and hands it to a person when the evidence isn't enough. Then you can browse the folders, read a summary code builds from the records, or ask a tool-calling agent, whose answer is shown only once code finds every number on the line it cites.

The core is domain-free; **medical** and **finance** are the two domain packs that prove it. The project took its current name on 2026-12-09, when it grew past medical documents ([ADR 0019](docs/adr/0019-intellidocs-routing-filing-and-folders.md)).

![Uploading a synthetic lab report: it is read page by page, passes its checks, and a click on a value's citation highlights its line in the transcription; then the routing and filing decisions](docs/images/intellidocs-demo.gif)

*A synthetic lab report from the committed dataset, processed on recorded model replies.*

## Headline results

Measured on committed synthetic datasets. Every count, with its interval and date, is on [Eval results](docs/eval-results.md).

| Measure | Result |
|---|---|
| Injected faults caught by the deterministic checks, gated in CI | Medical 1,471 of 1,503 (97.9%); finance 421 of 429 (98.1%) |
| Wrong values shown by the in-app chat, in any recorded run | 0; the latest runs passed 152 of 152 questions (67 over patients, 47 over invoices, 38 over both at once) |
| Chat answers right on the first try, scored step by step and gated in CI | 106 of 130 questions asked of the model (81.5%); the other 24 passed after code sent the first reply back. 27 made more tool calls than needed |
| Speed on a laptop CPU, no GPU, primary model | a chat question takes 52 s of model time at the median, 93 s at the 90th percentile; a document about 11 min (medical) or 14 min (invoice) at the median. Runs of 2026-11-22 (medical documents) and 2026-12-11 to 2026-12-13 (the rest) |
| Printed values read off the page, primary model | Medical 1,443 of 1,445 (99.9%); finance 470 of 471 (99.8%) |
| Medical end to end: unsafe errors, primary model | 1 of 204 items (0.49%, 95% CI 0.1%–2.7%), replayed through the current checks. Verification without a person waits until 1% is shown on real documents |
| Documents routed to a wrong domain | 0 of 399 routing-set runs and 0 of 30 held-out documents |

## Five-minute tour

1. [`scripts/src/pipeline/graph.py`](scripts/src/pipeline/graph.py): the LangGraph workflow, with its validate-and-repair loop and the fallback to the second model.
2. [`scripts/src/chat/engine.py`](scripts/src/chat/engine.py): the agent's tool loop. The model picks its tools, up to six calls in 240 seconds. Code checks the answer, sends a failed one back once with the reason, and otherwise shows no answer.
3. [`scripts/src/chat/check.py`](scripts/src/chat/check.py): the answer check that refuses any number not on the line it cites.
4. [`scripts/src/llm.py`](scripts/src/llm.py): every model call, with token caps, structured outputs, fallback and a circuit breaker.
5. [ADR 0004](docs/adr/0004-deterministic-checks-decide-routing.md): why deterministic checks, not a model, decide what a person must review.
6. [Eval results](docs/eval-results.md): every eval's latest number, with its interval and date.

## What it shows

**Agent orchestration and durability**

- **Durable runs.** A LangGraph graph with Postgres checkpoints, a job queue with leases and a heartbeat, and a lease check on every write. A crashed run resumes, and the model steps (transcription, classification, parse and repair) can be replayed and diffed against its stored reply ([ADR 0006](docs/adr/0006-durable-traceable-runs.md)).
- **Model fallback and a circuit breaker.** A primary and a fallback model, token caps on every call, and all model calls through one module ([ADR 0005](docs/adr/0005-local-models-with-fallback.md)).
- **Routing with no LLM.** Each pack's rules route first, then an embedding model with a measured margin, then a person ([ADR 0019](docs/adr/0019-intellidocs-routing-filing-and-folders.md)).
- **Domain packs.** One core and a static registry of packs behind one protocol, with a guard test that keeps every pack's vocabulary out of the core ([ADR 0018](docs/adr/0018-domain-packs.md)).

**Grounding and guardrails**

- **Models read; code decides (deterministic guardrails).** Replies are structured outputs constrained by JSON Schema. Derived values, flags, dates, routing to review and every page are built by code. The one thing a model writes, a short overview on a folder's summary, is checked word by word before it is shown ([ADR 0001](docs/adr/0001-extract-and-display.md), [ADR 0004](docs/adr/0004-deterministic-checks-decide-routing.md)).
- **Self-correction with validator feedback.** A parse that fails a check goes back to the model with each problem listed, and a document that still can't be traced goes to human-in-the-loop review ([ADR 0002](docs/adr/0002-two-model-steps.md), [ADR 0011](docs/adr/0011-clinician-review.md)).
- **A tool-calling agent with citation grounding.** Before an answer is shown, code checks that each number is on the line it cites and belongs to the patient or vendor it names, a guardrail against hallucinated values ([ADR 0017](docs/adr/0017-questions-on-a-patients-records.md)).
- **An MCP server** over the same read-only tool layer. It reads through the API, so permissions and the audit log apply to every call. It serves synthetic data only, by design, because what a tool returns goes to the client's own model ([API and MCP server](docs/api.md#mcp-server)).

**Evals**

- **Fault-injection evals in CI.** Code injects faults into correct records and answers, counts what the checks catch, and fails the build if a count drops below its committed baseline ([Running the evals](docs/evals/running.md#evals)).
- **Live evals with Wilson intervals**, plus LLM-as-a-judge with a rubric fixed before judging, and prompt-injection evals ([ADR 0009](docs/adr/0009-measured-evals.md), [Overview judge](docs/eval-judge.md)).
- **A record-and-replay harness.** Every model reply is recorded, so CI replays the evals offline and a regression shows up as a diff ([Running the evals](docs/evals/running.md#evals)).

**Production engineering**

- **A Go API** with server-side sessions, role-based permissions, organisation scope in every SQL query, an append-only audit log and least-privilege database roles ([ADR 0010](docs/adr/0010-staff-access-and-security.md), [Setup](docs/setup.md)).
- **LLM observability.** Each request is one trace down to each model call, exported as OpenTelemetry spans, with metrics on an admin page ([Runs, traces and replay](docs/how-it-works.md#runs-traces-and-replay)).
- **A Windows desktop app** that bundles the stack and installs **signed updates** ([ADR 0014](docs/adr/0014-desktop-release.md)).

## What the results mean

- **The deterministic checks catch almost every injected fault** in both packs, and CI holds each pack to its baseline. The router's rules send no document to a wrong domain ([Eval results](docs/eval-results.md#summary)).
- **The in-app chat shows nothing code hasn't checked.** Code refuses any number no tool returned and any answer that names someone outside the question's scope, and the latest runs of all three chats passed every question ([Chat evals](docs/evals/chat.md)).
- **Reading is strong, so the checks aim at parsing.** Both models read over 98% of printed values. The errors that matter come from turning lines into fields, which is where the checks and the repair loop work. The 1% bar is set for real documents, not for this dataset, so until it is shown there no document is marked verified without a person ([Under the current code](docs/evals/pipeline.md#under-the-current-code), [ADR 0004](docs/adr/0004-deterministic-checks-decide-routing.md)).
- **Most of the first round's failures were the system's own** (a check, a scorer, a question or a prompt), not the model's. Each was fixed with a test and measured again, and no check was relaxed to make a run pass ([What the evals found](docs/eval-findings.md)).
- **The finance checks traded review for safety:** fewer invoices pass with a wrong value, and more clean ones go to review ([What the evals found](docs/eval-findings.md#summary)).

## How it works

```mermaid
flowchart TB
    subgraph app["The app: on the desktop, one launcher starts and stops all of these"]
        direction LR
        UI["React SPA"] -->|"REST, session cookie"| API["Go API<br/>sessions, permissions,<br/>audit log"]
        API -->|"internal token"| AI["Python AI service<br/>LangGraph pipeline,<br/>chat, summaries"]
        API --> DB[("PostgreSQL")]
        AI --> DB
    end
    USER(["Browser or app window"]) --> UI
    AI -->|"every model call<br/>through llm.py"| OL["Ollama<br/>qwen3.5:4b (primary)<br/>gemma4:e2b (fallback)<br/>all-minilm (routing)"]
    CLIENT(["MCP client"]) -->|"stdio"| MCP["MCP server<br/>read-only tools"]
    MCP -.->|"REST, as a reviewer account<br/>(development, synthetic data)"| API
```

Each uploaded document runs through this graph (`scripts/src/pipeline/graph.py`):

```mermaid
flowchart TD
    Q(["queued upload"]) --> open["open<br/>page images"]
    open --> transcribe["transcribe<br/>one page per call"]
    transcribe -->|"a page left"| transcribe
    transcribe -->|"every page read"| route["route<br/>rules, then embeddings"]
    route -->|"a pack's domain"| classify["classify<br/>the pack's types"]
    route -->|"no pack, or not decided"| validate
    classify -->|"a type it parses"| parse["parse<br/>one part per call"]
    classify -->|"something else"| validate
    parse -->|"a part left"| parse
    parse -->|"parsed"| validate["validate<br/>checks in code"]
    parse -->|"reply doesn't fit"| repair["repair<br/>the problems listed"]
    validate -->|"errors, tries left"| repair
    repair -->|"parsed"| validate
    repair -->|"still doesn't fit"| repair
    validate -->|"primary's 3 tries used"| fallback["fallback<br/>to the second model"]
    fallback --> parse
    validate -->|"no errors, or no tries left"| render["render<br/>the page, built by code"]
    render --> finish["finish<br/>signals, filing, save"]
    finish --> passed(["checks_passed"])
    finish --> review(["needs_review"])
```

Each step is described on [How it works](docs/how-it-works.md#the-document-pipeline).

## In the app

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/document-citations-dark.png">
  <img src="docs/images/document-citations.png" alt="A synthetic lab report's values beside its original upload; the Haemoglobin value's citation is selected and its line is highlighted in the page transcription">
</picture>

*Every value beside the original upload. Choosing a citation highlights the line it was read from.*

![A question about a synthetic patient's haemoglobin, answered with three values, each citing its page and line, and the trend worked out by code](docs/images/folder-chat.png)

*A question asked live to `qwen3.5:4b` on the synthetic data. Each value cites its line, and code works out the trend.*

![The full trace of a document's run: open, transcribe, route, classify, parse, validate, repair, validate again, render and finish, with each step's model and timing](docs/images/run-trace.png)

*A run's full trace, on recorded replies (hence the short timings). Each step shows its model and tokens. Validation sent the parse back for one repair, then the document passed.*

## Design trade-offs

- **Small local models, on purpose.** By default no document leaves the machine, and the evals measure how far deterministic checks can make up for a 4B model's errors. Any other model would need its own evals. The desktop app can't use a cloud model at all, and any other setup refuses one unless its documents are declared synthetic. The price is minutes per page on a CPU ([What goes online](docs/data-and-threats.md#what-goes-online)).
- **Typed tools over vector retrieval.** The chat doesn't retrieve text chunks by similarity. It calls read-only tools over the parsed records, which return each value with its document, page and line, so code can check every number in an answer against its source ([ADR 0012](docs/adr/0012-shared-tool-layer.md), [ADR 0017](docs/adr/0017-questions-on-a-patients-records.md)).
- **Two model steps per document.** Each page is transcribed into numbered lines, then parsed in parts small enough for a 4B model. That gives every value a line to cite ([ADR 0002](docs/adr/0002-two-model-steps.md)).
- **Strict checks over a smooth experience.** A document whose values can't all be traced goes to review, even when every value is right.
- **A visible duplicate folder over a wrong merge.** Names are matched exactly after normalising, never fuzzily. A misspelt name makes a second folder you can merge, not a silent guess that two different names are one person.
- **Synthetic data in the repository.** Everything can be shared and re-run, but nothing has been shown on real documents yet.

## Status and limits

A personal research project, not a medical device, and nothing here is medical, tax or legal advice. It is measured on synthetic documents only. The small models make reading errors that the checks don't always catch, so a value can be wrong. Photos get no preparation and handwriting isn't measured. Every known limit, with its evidence, is on [Limitations](docs/limitations.md).

## How this was built

I built IntelliDocs with Claude Code as a pair programmer. I set the architecture and recorded each decision in an [ADR](docs/adr/README.md), designed the evals and the baselines CI holds them to, and reviewed the changes. [CLAUDE.md](CLAUDE.md) holds the rules every change must keep, whoever writes it, and the tests and fault checks enforce them.

## Quick start

You need Go 1.25+, Node.js 22+, Python 3.10+, PostgreSQL 17+ and Ollama.

```bash
git clone https://github.com/sagnik31/intellidocs.git && cd intellidocs
createdb -U postgres intellidocs && psql -U postgres -d intellidocs -f db/schema.sql
ollama pull qwen3.5:4b && ollama pull gemma4:e2b && ollama pull all-minilm
```

Then install each service's dependencies, set the shared `INTERNAL_API_TOKEN`, start the three services and create the development accounts, as [Setup](docs/setup.md) describes. To run the models elsewhere, on a GPU machine or a free hosted tier (synthetic documents only), see [Model providers](docs/setup.md#model-providers). To see the pipeline without Ollama, `python -m demo` from `scripts/src` (with PostgreSQL running and `INTELLIDOCS_ENV=dev`) runs two dataset documents through the real graph from recorded model replies.

## Windows desktop app

For one person on one Windows computer there is an installer (on the [releases page](https://github.com/sagnik31/IntelliDocs/releases)) that runs the whole app locally, with its own database, on the Ollama you already have. There is nothing to configure and no password, and it downloads the three models only when you click Download. It opens in a window of its own and keeps running in the tray, so documents are read while the window is closed, and Windows tells you when they finish. It also backs up and restores everything from its status page, and updates itself when you ask: **Check for updates** finds a newer release, and **Install** checks its signature and makes a backup first. The app goes online only when you ask ([What goes online](docs/data-and-threats.md#what-goes-online)). It is the same research demo, not a medical device. See [Windows desktop app](docs/desktop.md) for the requirements, the SmartScreen warning (the installer isn't code-signed), where the data goes, updates, backups and how the installer is built.

## Documentation

| Page | What's in it |
|---|---|
| [How it works](docs/how-it-works.md) | The services, each pipeline step, routing and filing, folders, runs, traces and metrics, summaries, the chat, accounts and login |
| [Design decisions](docs/adr/README.md) | Architecture decision records: what was decided, the alternatives rejected, the trade-offs |
| [Eval results](docs/eval-results.md) | The latest result of every eval, with links to each eval's dated runs under [docs/evals/](docs/evals/) |
| [What the evals found](docs/eval-findings.md) | What the rounds of live evals found, what was fixed, and what stays open |
| [Overview judge](docs/eval-judge.md) | How the overviews were judged, the verdicts and the findings |
| [Model recommendation](docs/model-recommendation.md) | Which model to use where, and whether a better one is needed |
| [Limitations](docs/limitations.md) | What isn't built, and what the checks let through |
| [Checks and review codes](docs/checks.md) | Every check code runs on a document, and what each review code means |
| [Finance](docs/finance.md) | The second domain pack: what it reads, derives and checks, its folders, spend page, chat and fault checks |
| [Where document data goes](docs/data-and-threats.md) | Data flow, what goes online, what is protected, the threat model |
| [Setup and configuration](docs/setup.md) | Installation, every setting, the least-privilege database roles |
| [Windows desktop app](docs/desktop.md) | The installer: requirements, install, data folder, upgrades and backups, uninstall, building it |
| [API and MCP server](docs/api.md) | REST routes, internal routes, the MCP server's tools and how to connect a client |
| [Development](docs/development.md) | Repository layout, frontend design, schema changes, checks and tests |
| [Running the evals](docs/evals/running.md) | The synthetic dataset, every eval and how to run it, and what the reports hold |
| [CLAUDE.md](CLAUDE.md) | How to work on the code: commands, the rules the code depends on, conventions (for Claude Code and for people) |

## Before a real deployment

The scope here is complete. These are the steps a real deployment would need first:

- A full live run of the medical pipeline under the current checks (measured so far by a replay); then, if the checks still aren't enough, a larger model for parsing, of a size that can run locally, measured first at a free hosted tier
- Preparing phone photos (deskew, crop, rotation) and measuring them, and documents photographed as several images
- Measuring signal precision and the escape rate from reviewers' audit samples
- A trial on real documents with the people who would use it, after the work that needs: encryption at rest, and for a shared server TLS and single sign-on

## License

IntelliDocs's own code is under the [MIT licence](LICENSE). The Windows installer bundles PyMuPDF, so the installer as a whole is offered under the [AGPL-3.0](packaging/windows/licenses/AGPL-3.0.txt); the source of each release is this repository at the release's tag.
