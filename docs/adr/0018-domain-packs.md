# 0018. One agentic core with domain packs: medicine is one pack, finance the second

- **Status:** Accepted, 2026-12-05, delegated by the owner; to be reviewed by the owner. Built 2026-12-05: the core and the medical pack (`46789f7`), the finance pack in the pipeline (`ccee4c9`), cases in the database and the API (`04b7cd5`), the folder and invoice screens (`d6cf4d7`), and questions about a folder on the chat core (`861d89c`). The medical evals replay identically and its two fault checks keep their counts. Review of an invoice's values built 2026-12-07 (`d6d75bc`, the AI service; its screens and audit rule the same day; [0011](0011-clinician-review.md)). Not measured: any live run of the finance pack or its chat. Amended 2026-12-07 by the owner: Med-Sum covers two domains, both of transaction documents, medical and finance; the invoice pack is renamed the **finance pack** (invoices and receipts), its domain and run pack `finance` and its version `finance-1`.

## Context

Med-Sum began as a reader of medical documents, and its agentic loop grew up inside that domain: the graph's nodes import the lab-report schema, the validators know about reference ranges, the chat's tools find a patient's test results. Most of what makes the loop trustworthy has nothing to do with medicine, though. Transcribing a page and then parsing it in parts ([0002](0002-two-model-steps.md)), keeping printed values apart from the values code derives ([0003](0003-printed-and-derived-values.md)), routing on deterministic checks ([0004](0004-deterministic-checks-decide-routing.md)), two local models with a fallback and a circuit breaker ([0005](0005-local-models-with-fallback.md)), durable runs with leases ([0006](0006-durable-traceable-runs.md)), pages built by code ([0007](0007-pages-built-by-code.md)), measured evals ([0009](0009-measured-evals.md)), one tool layer with a citation on every entry ([0012](0012-shared-tool-layer.md)) and a chat whose answers code checks before they are shown ([0017](0017-questions-on-a-patients-records.md)) are rules about documents, models and evidence. They would serve any kind of document that has printed values a person must be able to trust.

Keeping them tied to medicine has costs. A second kind of document would mean copying the loop and letting the copies drift. The medical rules and the general ones can't be told apart in the code, so a change to one risks the other. And the claim the project makes, that small local models are safe to use when code checks everything they produce, is only shown for one domain.

A second domain proves the split. Invoices and receipts were chosen: their values can be checked by code (lines add up to totals, tax follows its rate, a GSTIN has a checksum), a person can judge the output by eye, and synthetic invoices are easy to generate.

## Decision

**One core, many domain packs.** The AI service (`scripts/src/`) is a domain-free core and a set of domain packs under `scripts/src/domains/`. Medicine is one pack (`domains/medical/`), finance the second (`domains/finance/`: invoices and receipts). These two are the scope: no third pack and no other finance document types are added without the owner, though the core stays free of any pack's name, so a third could be added without changing it.

**What the core owns:** the graph, its nodes and its routing (`pipeline/`); every model call (`llm.py`, `model_health.py`, `providers.py`); the job queue, leases and heartbeat (`document_jobs.py`); runs, steps and provenance (`observability/`); page transcription and its prompt; the citation model (page and lines) and the read-only tool layer's shell; the chat's tool loop, budgets, answer check, citations, store and audit; the MCP server's shell; the eval harness (cassettes, replay, resume, history, compare) and the fault-check framework.

**What a pack owns:** its document types and the classify rules among them; its parse prompts; its record schema, printed and derived ([0003](0003-printed-and-derived-values.md)); its derive code; its validators and the routing signals that are domain rules; its pages; its summary, if it has one; its chat tools and fixed sentences; its synthetic dataset, answer keys, eval scoring keys and fault classes, with a fault-check baseline of its own.

**The pack is a typed protocol.** `domains/base.py` defines `DomainPack`, a `typing.Protocol`: the pack's name and version, its document types, the classify prompt and keyword rule, the parse prompt, parse model and record builder per type, its validators, its signal rules, its page renderer, its chat tools and its eval hooks. The graph's nodes ask the pack for each of these and do the rest themselves. The graph keeps one shape for every pack: a step a pack needs is a hook inside an existing node, never a node of its own, so `GRAPH_VERSION` changes only when the graph's shape does.

**The registry is static.** `domains/__init__.py` lists the packs in a fixed mapping from name to pack. A pack is added by adding a package and a line to that mapping in a commit. There are no entry points, no plugins found at run time and no packs read from configuration: what can run is what the repository holds and its tests cover.

**A case belongs to one pack, chosen when it is created.** The core speaks of a *case*: the documents a person groups together, and the unit the chat's scope is fixed to. A case is a `(domain, id)` pair. Every upload into a case uses its pack; no model ever chooses a pack, and nothing classifies a document across packs. Inside a pack, its classify step chooses among the pack's own types, and `other` behaves as it always has: kept, transcribed, sent to review, not parsed.

**"Case" in the core, the pack's own word outside it.** Core code says `case`, `case_id` and `domain`. The medical pack and everything a person sees of it keep "patient": the `patients` table, its columns, its API routes, its JSON fields and its screens are unchanged. The finance pack's case is a **folder**, free-named ("Acme Traders FY26 purchases"), since vendor and buyer are read from each invoice, so any grouping works.

**Cases in the database.** A medical case is a row of `patients`, exactly as before: `("medical", patient_id)`. Every other pack's case is a row of a new table, `cases (id, org_id, domain, name, created_by, created_at, deleted_at, deleted_by)`, with `domain` checked against the known non-medical packs. A document belongs to exactly one of the two: `documents.case_id` sits beside `documents.patient_id`, both nullable, with `CHECK (num_nonnulls(patient_id, case_id) = 1)`. A case's soft delete, organisation scope in SQL, audit and grants follow the patient's ([0010](0010-staff-access-and-security.md)). The API routes for cases are `/cases`, and a case's documents and chat hang under it as a patient's do.

**The rules in CLAUDE.md hold in every pack.**

- *Models transcribe and parse; code decides.* Each pack's derived values, flags, dates, routing and pages are code ([0001](0001-extract-and-display.md), [0003](0003-printed-and-derived-values.md), [0004](0004-deterministic-checks-decide-routing.md), [0007](0007-pages-built-by-code.md)). An invoice's totals, tax amounts and dates are read as printed and checked by code; code never fills one in.
- *Never relax a check to make a document pass.* Each pack's fault check runs in CI against its own committed baseline.
- *Every value cites its page and lines*, on every page and in every tool answer, whatever the pack.
- *All model calls go through `llm.py`*, with the same two models and the same cloud rule ([0005](0005-local-models-with-fallback.md)). A pack has prompts, never a model of its own.
- *Case data stays out of logs, telemetry and audit details.* Invoice values, names and GSTINs are treated as patient values are: ids, counts and field names only ([0008](0008-patient-data-protection.md)).
- *Runs are durable and traceable*: the run record stores its pack's name and version beside the prompt hashes and models ([0006](0006-durable-traceable-runs.md)), and the JSON logs carry the pack name.
- *The three services stay consistent.* The Go API and the React app learn about a pack only where a person uses it: the medical pack's patients, and the finance pack's folders.

**The finance pack, first version.** Code checks that each line's quantity times unit price is its line total; that the lines add up to the subtotal; that subtotal, taxes, cess and round-off add up to the total, within a rounding tolerance the pack states; that each tax amount is its rate times its taxable amount; that a GSTIN has the right format and checksum; that an intra-state invoice charges CGST and SGST in equal halves and an inter-state one IGST, as the vendor's state and the place of supply say; that the invoice date can be read and the due date is not before it; that the invoice number, vendor and buyer are present; and that no other invoice in the folder has the same number from the same vendor. Each failed check is a finding that routes the invoice to review, as a medical finding does ([0004](0004-deterministic-checks-decide-routing.md)). Questions about a folder's invoices are answered by the same chat core, with the pack's tools: sums and counts are computed by code and cited to every line they use.

## Alternatives rejected

- **A copy of the loop per domain.** Quickest for the second domain, and the copies would drift: a fix to the answer check or a lease rule would have to be made twice, and the evals would measure two different things.
- **A pack read from configuration** (schemas, prompts and rules in YAML). Checks are code in this project because code can be tested; a rule interpreted from configuration is a second language with no tests of its own.
- **Packs found at run time** (entry points, a plugin folder). The desktop app ships a frozen build, and what runs must be what the tests covered.
- **Renaming "patient" to "case" everywhere** (table, routes, fields, screens). A large change to the medical pack's database, API and UI that would change nothing a clinician sees, risk every migration, and buy nothing the `(domain, id)` pair doesn't.
- **A model choosing the pack for each upload.** The only gain is skipping one choice a person makes once, when they create the case; the cost is a model deciding which rules check a document.
- **Moving patients into the cases table.** The medical pack's tables, MRN rules, triggers and audit already hold the patient; copying them into a generic table is a migration of every installed database for no behaviour.

## Consequences

- The medical pack behaves exactly as before: the split moved code, not behaviour, and every medical eval replays identically, with its fault check at the same counts.
- A new pack is a package, a line in the registry, its own prompts, dataset, fault classes and baseline, and the screens where a person uses it. It never changes a core rule.
- The core can't use a medical word for a generic thing, and a reviewer can check that it doesn't.
- Two kinds of case live in two tables. A query across every case of an organisation unions them; nothing needs that yet.
- A run in flight when the service is upgraded across the split has a checkpoint naming the medical classes by their old module paths; the checkpoint reader maps those old names to the moved modules, so such a run still resumes.
- The organisation's documents list and its needs-attention filter hold every pack's documents (2026-12-07): each row names its domain and its owner, a patient or a case, and the list filters by domain and by case beside the patient. Its audit row lists the cases it showed by id, as it lists the patients.
- The rename from invoices to finance is a database migration: the cases' domain, the records' `domain` key and the runs' `pack` are rewritten, and a run's recorded `pack_version` stays as it was. Names that describe the document rather than the pack keep it: the types `tax_invoice` and `receipt`, the prompt and schema files, the chat tools `list_invoices` and `find_invoice_values`. A run in flight across the upgrade names the pack's old module paths and domain in its checkpoint; the reader maps both, as it does for the medical move.
- The finance pack is measured only without a model until a live run records its replies; until then its accuracy is unknown, and the [limitations page](../limitations.md) says so.

## What would change it

A third domain whose documents don't fit "transcribe each page, then parse it into printed values with citations" (a form that is mostly handwriting, a document that is mostly a picture); packs needing to differ in their models rather than their prompts; a need to classify uploads across packs, which would need its own measured eval before any model chose a pack.
