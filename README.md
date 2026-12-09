# IntelliDocs

**Checked, cited records of a patient's lab reports and prescriptions, for the clinicians of a hospital.**

Patients arrive with a folder of reports from different laboratories, in different layouts, often photographed on a phone. Before a consultation a doctor has minutes to find the latest haemoglobin, what was prescribed last time and what changed. IntelliDocs reads those documents for them. A local vision-language model transcribes every page and fills in a schema for the document's type. Deterministic code then derives numbers, ranges, flags and dates, checks every value against the page it came from, and sends anything it can't confirm to a clinician's review. Each document's page and the patient's cumulative summary are built by code from those records, so every value shown is printed on a document and cites the page and lines where.

Under the medical app is one domain-free agentic core: the graph, every model call, durable runs, the citation model, the checks' routing, the tool layer, the chat and the eval harness. What a kind of document means is a *domain pack* the core loads ([ADR 0018](docs/adr/0018-domain-packs.md)). Medicine is the first pack. The second, finance, reads Indian GST tax invoices and receipts into folders, checks their arithmetic and GST rules in code and answers questions about a folder with sums worked out by code ([Finance](docs/finance.md)). It shows that the core's rules are not medical ones.

By default, all model inference runs on the hospital's own machine through [Ollama](https://ollama.com), so documents never leave it. For synthetic documents only, such as the eval dataset, a model can also run on an OpenAI-compatible server or a free hosted tier (NVIDIA NIM, Mistral, Gemini), for testing on hardware too slow to run the evals; a real document is never sent to a cloud model.

> **Status:** a personal project, not a medical device. It has not been validated with clinicians or on real documents, and the models can misread a page, so a value can be wrong; nothing here is medical advice. The repository holds synthetic data only; do not use it with real patient data. See [Limitations](docs/limitations.md).

## What it does, and what it never does

- **One summary per patient**, built from every processed document: flagged and out-of-range values from the latest reports, the medicines on the latest prescription, diagnoses as printed, results over time, and every document in date order. Each value links to the lines it was read from, shown beside the original upload.
- **Nothing is paraphrased.** Values appear exactly as printed; anything code computed (a flag from the printed range, a unit conversion, doses a day, the document's date) is labelled *derived*.
- **No clinical judgement.** It doesn't diagnose, grade severity, suggest treatment or fill in what a document doesn't say. A trend is only "rising" or "falling", with the reports named. The only model-written prose, a short overview, is checked word by word against the facts.

## How wrong values are caught

1. **Deterministic checks decide what a clinician must see.** A value that doesn't trace to its line, doesn't match the PDF's own text, disagrees with its printed range, or carries an impossible date sends the document to `needs_review` with the reason in plain words ([ADR 0004](docs/adr/0004-deterministic-checks-decide-routing.md)).
2. **A clinician confirms or corrects, beside the reading.** A value is confirmed only with its own lines and its page of the original upload on screen. The correction is kept next to what the model read, never over it, and from then on every page shows the corrected value with its derived values worked out again ([ADR 0011](docs/adr/0011-clinician-review.md)).
3. **No document is verified without a clinician** until the models pass the safety gate. One that passes every check is `checks_passed`: done, and labelled as read by no person. One sent to review waits for a clinician to review its flagged values and sign it off ([ADR 0013](docs/adr/0013-model-choice-after-the-first-live-evals.md), [ADR 0011](docs/adr/0011-clinician-review.md)).
4. **A share of the documents that pass every check is audited** value by value, so the rate of errors that slip through is measured in use, not assumed.

## The approach

- **Extract and display, never infer.** The models read and transcribe; code derives and checks ([ADR 0001](docs/adr/0001-extract-and-display.md), [ADR 0003](docs/adr/0003-printed-and-derived-values.md)).
- **Two model steps per document**: transcribe each page into numbered lines, then parse the lines into a typed schema in parts small enough for a 4B model ([ADR 0002](docs/adr/0002-two-model-steps.md)).
- **Local models with a fallback** and a circuit breaker, each model on a configurable provider, and cloud models only for synthetic documents ([ADR 0005](docs/adr/0005-local-models-with-fallback.md)).
- **Durable, traceable runs**: every step, prompt, model and reply stored, resumable after a crash, replayable step by step ([ADR 0006](docs/adr/0006-durable-traceable-runs.md)).
- **Pages built by code**, so no model can add a diagnosis or an injected link ([ADR 0007](docs/adr/0007-pages-built-by-code.md)).
- **One read-only tool layer**, used by the repair step and served to MCP clients through the API, with a citation on every answer ([ADR 0012](docs/adr/0012-shared-tool-layer.md)).
- **Questions about a patient's records**: answers quote the records only, each value cited, and code checks every answer before it is shown; advice is refused ([ADR 0017](docs/adr/0017-questions-on-a-patients-records.md)).
- **One core, domain packs.** The core never names a domain; each pack brings its document types, prompts, record schema, derive code, checks, pages, chat tools, dataset and a fault-check baseline of its own. A case (a patient, or a folder of invoices) picks its pack when it is created, and no model chooses one ([ADR 0018](docs/adr/0018-domain-packs.md)).

```mermaid
flowchart LR
    S((start)) --> open --> T["transcribe<br/>(each page)"]
    T --> T
    T --> C[classify]
    C -->|"lab report,<br/>prescription"| P["parse<br/>(each part)"]
    C -->|other| V[validate]
    P --> P
    P --> V
    P -->|"reply refused<br/>or cut off"| R[repair]
    V -->|error findings| R
    R --> V
    P -->|"tries<br/>used up"| F[fallback model]
    R -->|"tries<br/>used up"| F
    V -->|error findings left| F
    F --> P
    V --> RE[render] --> FI[finish]
    FI --> E1([checks_passed])
    FI --> E2([needs_review])
```

A React app talks to a Go API, which hands documents to a Python AI service running this [LangGraph](https://langchain-ai.github.io/langgraph/) graph; all three share one PostgreSQL database. See [how it works](docs/how-it-works.md).

## Results so far

Measured on a committed synthetic dataset of 25 documents for 6 fictional patients, with a 95% Wilson interval on every count ([ADR 0009](docs/adr/0009-measured-evals.md)).

| The checks alone, without a model (`python -m evals.faultcheck`) | Result |
|---|---|
| Injected faults caught | 1421/1453 (97.8%, 95% CI 96.9%-98.4%) |
| Faults in a value, unit, strength, frequency or date caught | all, but for 6 of 154 units left out (results printed as lines, with no unit column) |
| Dropped lab results caught | 161/167 |
| Value misreads in the transcription caught | 110/130 (all 20 missed were on pages without a text layer) |

The first live eval suite ran on both local models on 2026-11-21 and 2026-11-22. A stronger model, `claude-opus-5-5`, then judged the patient overviews against a rubric whose thresholds were fixed before judging.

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

**The decision** ([ADR 0013](docs/adr/0013-model-choice-after-the-first-live-evals.md), accepted 2026-11-23): keep `qwen3.5:4b` as primary, keep `gemma4:e2b` as the fallback for reading and parsing only, and send every document to a clinician until the safety gate passes (since 2026-11-30 only the documents a check flags wait for a sign-off; one that passes every check is labelled as read by no person, [ADR 0011](docs/adr/0011-clinician-review.md)). To close the gap, extend the checks first, then try a larger local model for parsing if needed. All of it is built: two new checks catch the kinds of misplaced field 7 of `qwen3.5:4b`'s 8 unsafe items in auto-verified documents came from, and the overview check now rejects an overview that leaves out an allergy or the latest prescription. The numbers above are from before those changes, except the row measured under the current checks: they cut `qwen3.5:4b`'s unsafe errors from 10 to 3 of 204, still above the gate. The numbers are on [Live eval results](docs/eval-results.md), the judging on [Overview judge](docs/eval-judge.md), the reasoning on [Model recommendation](docs/model-recommendation.md), and the full reports in [`scripts/evals/reports/`](scripts/evals/reports/README.md). The MCP client eval hasn't been run yet. What each eval measures is in [Development](docs/development.md#evals).

## Design trade-offs

- **Small local models over a large cloud one.** Documents stay on the hospital's machine, at the price of minutes per page on a CPU. Whether a 4B model is good enough is what the evals measure. Larger models can be measured on the synthetic dataset at a free hosted tier, which tells whether a size of model a hospital could run locally would be good enough.
- **Strict checks over a smooth experience.** A document whose values can't all be traced goes to review, even when every value is right.
- **Synthetic data in the repository.** Everything can be shared and re-run; nothing has been shown on real documents yet.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 18, React Router, Vite, Tailwind CSS |
| Backend | Go (`net/http`), pgx, argon2id passwords, server-side sessions |
| AI service | Python, FastAPI, PyMuPDF, psycopg 3, Ollama Python client, an OpenAI-compatible adapter (httpx) |
| Pipeline | LangGraph, with Postgres checkpoints; Pydantic record schemas |
| Models | `qwen3.5:4b` (primary), `gemma4:e2b` (fallback), both local by default; any model on Ollama, an OpenAI-compatible server or a free hosted tier for synthetic documents |
| Database | PostgreSQL |

## Quick start

You need Go 1.25+, Node.js 22+, Python 3.10+, PostgreSQL 17+ and Ollama.

```bash
git clone https://github.com/sagnik31/intellidocs.git && cd intellidocs
createdb -U postgres intellidocs && psql -U postgres -d intellidocs -f db/schema.sql
ollama pull qwen3.5:4b && ollama pull gemma4:e2b && ollama pull all-minilm
```

Then install each service's dependencies, set the shared `INTERNAL_API_TOKEN`, start the three services and create the development accounts, as [Setup](docs/setup.md) describes. To run the models elsewhere, on a GPU machine or a free hosted tier, see [Model providers](docs/setup.md#model-providers). To see the pipeline without Ollama, `python -m demo` from `scripts/src` (with PostgreSQL running and `INTELLIDOCS_ENV=dev`) runs two dataset documents through the real graph from the recorded model replies of the first live eval run.

## Windows desktop app

For one person on one Windows computer there is an installer (on the [releases page](https://github.com/sagnik31/intellidocs/releases)) that runs the whole app locally, with its own database, on the Ollama you already have. There is nothing to configure and no password, and it downloads the two models only when you click Download. It opens in a window of its own and keeps running in the tray, so documents are read while the window is closed, and Windows tells you when they finish. Beside what the server build does, it lists every document with a "needs attention" filter, prints a document or the summary with every value's page and lines (or saves it as a PDF), exports a patient's records as one zip, backs up and restores everything from its status page, and installs a newer signed release when you click Check for updates. It is the same research demo, not a medical device. See [Windows desktop app](docs/desktop.md) for the requirements, the SmartScreen warning (the installer isn't code-signed), where the data goes, notifications, updates, backups and restores, and how the installer is built.

## Documentation

| Page | What's in it |
|---|---|
| [How it works](docs/how-it-works.md) | The services, each pipeline step, runs and replay, the patient summary, accounts and login |
| [Design decisions](docs/adr/README.md) | Architecture decision records: what was decided, the alternatives rejected, the trade-offs |
| [Where patient data goes](docs/data-and-threats.md) | Data flow, what is protected, the threat model |
| [Setup and configuration](docs/setup.md) | Installation, every setting, the least-privilege database roles |
| [Windows desktop app](docs/desktop.md) | The installer: requirements, install, data folder, upgrades and backups, uninstall, building it |
| [Finance](docs/finance.md) | The second domain pack: what it reads, derives and checks, its folders, screens, chat and fault checks |
| [API and MCP server](docs/api.md) | REST routes, internal routes, the MCP server's tools and how to connect a client |
| [Development](docs/development.md) | Repository layout, checks and tests, the synthetic dataset, the evals |
| [Live eval results](docs/eval-results.md) | Every live eval on both models, side by side, and what they show |
| [Overview judge](docs/eval-judge.md) | How the overviews were judged, the verdicts and the findings |
| [Model recommendation](docs/model-recommendation.md) | Which model to use where, and whether a better one is needed |
| [Limitations](docs/limitations.md) | What isn't built, and what the checks let through |
| [CLAUDE.md](CLAUDE.md) | How to work on the code: commands, the rules the code depends on, conventions (for Claude Code and for people) |

## Roadmap

- A full live eval run under the current checks (so far measured by a replay, with the 13 changed recordings re-recorded), the reasoning stage and the overview included; then, if the checks still aren't enough, a larger model for parsing, of a size a hospital could run locally, measured first at a free hosted tier
- The MCP client eval
- The finance pack's first live run: recorded replies for its prompts and its chat, then review of an invoice's values in the app
- A recorded walk-through of the app
- A clinical pilot on a hospital's own documents, after the deployment work it needs (encryption at rest, TLS, single sign-on, integration with hospital systems)

## License

[MIT](LICENSE)
