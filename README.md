# IntelliDocs

**Put in any document. It is read by a local model, checked by code, filed into the right folder, and every value shown cites the page and lines it was read from.**

A household or a small office collects lab reports, prescriptions, pharmacy bills, tax invoices and letters, in every layout, often photographed on a phone. Finding the latest haemoglobin, or what one vendor billed in June, means opening them one by one. With IntelliDocs you upload them all, with no sorting first. The app works out what each document is, reads it, checks it and files it under the patient or vendor printed on it. You then browse the folders, read a summary of each, or ask a question and get an answer with its sources.

It knows two domains. **Medical** reads lab reports and prescriptions. **Finance** reads Indian GST tax invoices and receipts. Anything else is *other*: kept, transcribed and listed, never parsed.

Small models do the reading and deterministic code does the deciding. A vision-language model transcribes each page and fills in a schema for the document's type; code derives the numbers, flags and dates, checks every value against the page it came from, and sends what it can't confirm to a person. Underneath is one domain-free agentic core, and what a kind of document means is a *domain pack* the core loads ([ADR 0018](docs/adr/0018-domain-packs.md)).

By default every model runs on your own machine through [Ollama](https://ollama.com), and no document leaves it. [What goes online](docs/data-and-threats.md#what-goes-online) lists every network call the app can make.

> **Status:** a personal project, not a medical device. It has not been validated with clinicians or on real documents, and the models can misread a page, so a value can be wrong; nothing here is medical, tax or legal advice. The finance pack has not yet been run against a model at all. The repository holds synthetic data only; do not use it with real patient data. See [Limitations](docs/limitations.md).

## What it does, and what it never does

- **Routes and files by itself.** Rules place each document in a domain; when they can't, a small embedding model compares it with labelled examples, and when that isn't clear either, you choose. No language model decides. The document is then filed by the patient's or vendor's printed name. Every decision is kept with its evidence, and you can move, merge, split and label.
- **A summary per patient and per vendor**, built by code from every processed document: for a patient, flagged values, the latest prescription and results over time; for a vendor, totals by month and tax head. A spend page totals every invoice.
- **Answers with sources.** Ask about a folder, or documents you pick, medical and finance together if you like. Code checks every answer before it is shown: each number must be in the lines it cites, and belong to the person or vendor it names.
- **Nothing is paraphrased.** Values appear exactly as printed; anything code computed (a flag from the printed range, a unit conversion, a sum) is labelled *derived*.
- **No judgement of its own.** It doesn't diagnose, grade severity, or give medical, tax or legal advice, and it doesn't fill in what a document doesn't say. The only model-written prose on a summary, a short overview, is checked word by word against the facts.

## How wrong values are caught

1. **Deterministic checks decide what a person must see.** A value that doesn't trace to its line or doesn't match the PDF's own text, a flag that disagrees with its printed range, an invoice that doesn't add up, a GSTIN with a wrong check character or an impossible date sends the document to `needs_review` with the reason in plain words ([ADR 0004](docs/adr/0004-deterministic-checks-decide-routing.md)).
2. **A reviewer confirms or corrects, beside the reading.** A value is confirmed only with its own lines and its page of the original upload on screen. The correction is kept next to what the model read, never over it, and from then on every page shows the corrected value with its derived values worked out again. A correction also re-runs the checks that compare documents, such as the duplicate-invoice check ([ADR 0011](docs/adr/0011-clinician-review.md)).
3. **No document is verified without a person** until the models pass the safety gate. One that passes every check is `checks_passed`: done, and labelled as read by no person. One sent to review waits for a reviewer to go through its flagged values and sign it off ([ADR 0013](docs/adr/0013-model-choice-after-the-first-live-evals.md), [ADR 0011](docs/adr/0011-clinician-review.md)).
4. **A share of the documents that pass every check is offered for audit** value by value, so the rate of errors that slip through can be measured in use, not assumed.

## The approach

- **Extract and display, never infer.** The models read and transcribe; code derives and checks ([ADR 0001](docs/adr/0001-extract-and-display.md), [ADR 0003](docs/adr/0003-printed-and-derived-values.md)).
- **Routing with no LLM**: each pack's rules, then an embedding model with a measured margin, then you. A document the embedding model placed waits for your confirmation ([ADR 0019](docs/adr/0019-intellidocs-routing-filing-and-folders.md)).
- **Two model steps per document**: transcribe each page into numbered lines, then parse the lines into a typed schema in parts small enough for a 4B model ([ADR 0002](docs/adr/0002-two-model-steps.md)).
- **Local models with a fallback** and a circuit breaker, each model on a configurable provider, and cloud models only for synthetic documents ([ADR 0005](docs/adr/0005-local-models-with-fallback.md)).
- **Durable, traceable runs**: every step, prompt, model and reply stored, resumable after a crash, replayable step by step, and readable in the app as one timeline from the request to each model call ([ADR 0006](docs/adr/0006-durable-traceable-runs.md)).
- **Pages built by code**, so no model can add a diagnosis or an injected link ([ADR 0007](docs/adr/0007-pages-built-by-code.md)).
- **One read-only tool layer**, used by the repair step and served to MCP clients through the API, with a citation on every answer ([ADR 0012](docs/adr/0012-shared-tool-layer.md)).
- **Questions answered from the records only**, each value cited, each answer checked by code before it is shown; advice is refused ([ADR 0017](docs/adr/0017-questions-on-a-patients-records.md)).
- **One core, domain packs.** The core never names a domain; each pack brings its document types, prompts, record schema, derive code, checks, pages, chat tools, dataset and a fault-check baseline of its own. A guard test keeps the packs' words out of the core ([ADR 0018](docs/adr/0018-domain-packs.md)).

```mermaid
flowchart LR
    S((start)) --> open --> T["transcribe<br/>(each page)"]
    T --> T
    T --> RO["route<br/>(rules, embeddings)"]
    RO -->|"medical,<br/>finance"| C[classify]
    RO -->|"other,<br/>or you choose"| V
    C -->|"a type the<br/>pack parses"| P["parse<br/>(each part)"]
    C -->|any other type| V[validate]
    P --> P
    P --> V
    P -->|"reply refused<br/>or cut off"| R[repair]
    V -->|error findings| R
    R --> V
    P -->|"tries<br/>used up"| F[fallback model]
    R -->|"tries<br/>used up"| F
    V -->|error findings left| F
    F --> P
    V --> RE[render] --> FI["finish<br/>(and file)"]
    FI --> E1([checks_passed])
    FI --> E2([needs_review])
```

A React app talks to a Go API, which hands documents to a Python AI service running this [LangGraph](https://langchain-ai.github.io/langgraph/) graph; all three share one PostgreSQL database. See [how it works](docs/how-it-works.md).

## Results so far

Measured on committed synthetic datasets, the medical one 25 documents for 6 fictional patients, with a 95% Wilson interval on the headline counts ([ADR 0009](docs/adr/0009-measured-evals.md)). The first table needs no model: code injects one fault at a time and counts what the checks catch, and CI fails when a count drops below its committed baseline.

| The checks alone, without a model | Result |
|---|---|
| Medical: injected faults caught (`evals.faultcheck`) | 1421/1453 (97.8%, 95% CI 96.9%-98.4%) |
| Medical: faults in a value, unit, strength, frequency or date caught | all, but for 6 of 154 units left out (results printed as lines, with no unit column) |
| Medical: dropped lab results caught | 161/167 |
| Medical: value misreads in the transcription caught | 110/130 (all 20 missed were on pages without a text layer) |
| Finance: injected faults caught (`evals.faultcheck --pack finance`) | 327/335 |
| Routing: documents the rules sent to a wrong domain, clean or faulted | 0 |
| Filing: two different people or vendors filed together | 0, except names that normalise the same ([Limitations](docs/limitations.md)) |
| Chat over several patients and vendors: changed numbers caught | 478/494 (the rest match another number on the cited line) |

The live evals so far are of the medical pack. The first suite ran on both local models on 2026-11-21 and 2026-11-22. A stronger model, `claude-opus-5-5`, then judged the patient overviews against a rubric whose thresholds were fixed before judging.

| Live evals (`qwen3.5:4b` / `gemma4:e2b`) | Result |
|---|---|
| Transcription value recall (gate: 95%) | 99.9% / 98.3% |
| Unsafe errors, whole pipeline (gate: 1%) | 10/204 / 27/204: **neither passes** |
| Unsafe errors inside auto-verified documents | 8/149 / 9/78 |
| The same two, under the current checks (replay, 2026-11-27) | 3/204 (1.47%) / 14/204; 1/143 / 4/74: **neither passes** |
| Records the other model had to finish as fallback | 2/25 / 23/25 |
| Prompt-injection attacks followed | 0/6 / 1/6 |
| Overviews the check showed | 5/6 / 1/6 |
| Shown overviews with a false sentence, by the judge | 0/5 / 0/1 |
| Judge's outcome for the overview | primary / not usable (left out a drug allergy) |

**The decision** ([ADR 0013](docs/adr/0013-model-choice-after-the-first-live-evals.md), accepted 2026-11-23): keep `qwen3.5:4b` as primary, keep `gemma4:e2b` as the fallback for reading and parsing only, and send every document to a person until the safety gate passes (since 2026-11-30 only the documents a check flags wait for a sign-off; one that passes every check is labelled as read by no person, [ADR 0011](docs/adr/0011-clinician-review.md)). To close the gap, extend the checks first, then try a larger local model for parsing if needed. All of it is built: two new checks catch the kinds of misplaced field 7 of `qwen3.5:4b`'s 8 unsafe items in auto-verified documents came from, and the overview check now rejects an overview that leaves out an allergy or the latest prescription. The numbers above are from before those changes, except the row measured under the current checks: they cut `qwen3.5:4b`'s unsafe errors from 10 to 3 of 204, still above the gate. The numbers are on [Live eval results](docs/eval-results.md), the judging on [Overview judge](docs/eval-judge.md), the reasoning on [Model recommendation](docs/model-recommendation.md), and the full reports in [`scripts/evals/reports/`](scripts/evals/reports/README.md). The re-architecture into IntelliDocs left the medical pack's recorded requests and results unchanged, so these runs were not repeated. Not run live yet: the finance pack, the embedding model's routing on documents outside its set, the chat over several patients and vendors, and the MCP client. What each eval measures is in [Development](docs/evals/running.md#evals).

## Design trade-offs

- **Small local models over a large cloud one.** Documents stay on your machine, at the price of minutes per page on a CPU. Whether a 4B model is good enough is what the evals measure. Larger models can be measured on the synthetic dataset at a free hosted tier, which tells whether a model you could run locally would be good enough.
- **A visible duplicate folder over a wrong merge.** Names are matched exactly after normalising, never fuzzily: a misspelt name makes a second folder you can merge, not two people's records in one.
- **Strict checks over a smooth experience.** A document whose values can't all be traced goes to review, even when every value is right.
- **Synthetic data in the repository.** Everything can be shared and re-run; nothing has been shown on real documents yet.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 18, React Router, Vite, Tailwind CSS |
| Backend | Go (`net/http`), pgx, argon2id passwords, server-side sessions |
| AI service | Python, FastAPI, PyMuPDF, psycopg 3, Ollama Python client, an OpenAI-compatible adapter (httpx) |
| Pipeline | LangGraph, with Postgres checkpoints; Pydantic record schemas |
| Models | `qwen3.5:4b` (primary) and `gemma4:e2b` (fallback) read and parse; `all-minilm` (embeddings) helps route. All local by default; for synthetic documents only, the first two can be any model on an OpenAI-compatible server or a free hosted tier |
| Observability | OpenTelemetry-shaped spans and metrics, read in the app; optional export to files and a local collector |
| Database | PostgreSQL |

## Quick start

You need Go 1.25+, Node.js 22+, Python 3.10+, PostgreSQL 17+ and Ollama.

```bash
git clone https://github.com/sagnik31/intellidocs.git && cd intellidocs
createdb -U postgres intellidocs && psql -U postgres -d intellidocs -f db/schema.sql
ollama pull qwen3.5:4b && ollama pull gemma4:e2b && ollama pull all-minilm
```

Then install each service's dependencies, set the shared `INTERNAL_API_TOKEN`, start the three services and create the development accounts, as [Setup](docs/setup.md) describes. To run the models elsewhere, on a GPU machine or a free hosted tier (synthetic documents only), see [Model providers](docs/setup.md#model-providers). To see the pipeline without Ollama, `python -m demo` from `scripts/src` (with PostgreSQL running and `INTELLIDOCS_ENV=dev`) runs two dataset documents through the real graph from the recorded model replies of the first live eval run.

## Windows desktop app

For one person on one Windows computer there is an installer (on the [releases page](https://github.com/sagnik31/intellidocs/releases)) that runs the whole app locally, with its own database, on the Ollama you already have. There is nothing to configure and no password, and it downloads the three models only when you click Download. It opens in a window of its own and keeps running in the tray, so documents are read while the window is closed, and Windows tells you when they finish. Beside what the server build does, it backs up and restores everything from its status page, and installs a newer signed release when you click Check for updates. It goes online only when you ask ([What goes online](docs/data-and-threats.md#what-goes-online)). It is the same research demo, not a medical device. See [Windows desktop app](docs/desktop.md) for the requirements, the SmartScreen warning (the installer isn't code-signed), where the data goes, notifications, updates, backups and restores, and how the installer is built.

## Documentation

| Page | What's in it |
|---|---|
| [How it works](docs/how-it-works.md) | The services, each pipeline step, routing and filing, folders, runs, traces and metrics, summaries, the chat, accounts and login |
| [Design decisions](docs/adr/README.md) | Architecture decision records: what was decided, the alternatives rejected, the trade-offs |
| [Where patient data goes](docs/data-and-threats.md) | Data flow, what goes online, what is protected, the threat model |
| [Setup and configuration](docs/setup.md) | Installation, every setting, the least-privilege database roles |
| [Windows desktop app](docs/desktop.md) | The installer: requirements, install, data folder, upgrades and backups, uninstall, building it |
| [Finance](docs/finance.md) | The second domain pack: what it reads, derives and checks, its folders, spend page, chat and fault checks |
| [API and MCP server](docs/api.md) | REST routes, internal routes, the MCP server's tools and how to connect a client |
| [Development](docs/development.md) | Repository layout, checks and tests, the synthetic dataset, the evals |
| [Live eval results](docs/eval-results.md) | Every live eval on both models, side by side, and what they show |
| [What the evals found](docs/eval-findings.md) | What the two rounds of live evals found, what was fixed, and what stays open |
| [Overview judge](docs/eval-judge.md) | How the overviews were judged, the verdicts and the findings |
| [Model recommendation](docs/model-recommendation.md) | Which model to use where, and whether a better one is needed |
| [Limitations](docs/limitations.md) | What isn't built, and what the checks let through |
| [CLAUDE.md](CLAUDE.md) | How to work on the code: commands, the rules the code depends on, conventions (for Claude Code and for people) |

## Roadmap

- A full live eval run under the current checks (so far measured by a replay, with the 13 changed recordings re-recorded), the reasoning stage and the overview included; then, if the checks still aren't enough, a larger model for parsing, of a size that can run locally, measured first at a free hosted tier
- The MCP client eval
- The finance pack's first live run, with recorded replies for its prompts, its overview and its chat; then live runs of routing's embedding step and of the chat over several patients and vendors
- A recorded walk-through of the app
- A trial on real documents with the people who would use it, after the work that needs (encryption at rest, and for a shared server TLS and single sign-on)

## License

[MIT](LICENSE)
