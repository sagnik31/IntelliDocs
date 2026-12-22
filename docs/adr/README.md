# Architecture decision records

Why IntelliDocs is built the way it is. Each record opens with one page: the problem, what was decided, what was rejected and why, what it costs, and what would change it. Five of them, [0002](0002-two-model-steps.md), [0004](0004-deterministic-checks-decide-routing.md), [0005](0005-local-models-with-fallback.md), [0006](0006-durable-traceable-runs.md) and [0017](0017-questions-on-a-patients-records.md), go on to a **Rationale**: the evidence behind the decision, and what changed on the way to it.

| # | Decision |
|---|---|
| [0001](0001-extract-and-display.md) | The app shows what a document prints and what code works out from it, never what a model thinks |
| [0002](0002-two-model-steps.md) | Reading a page takes two model steps: transcribe it, then parse the text |
| [0003](0003-printed-and-derived-values.md) | The model copies what is printed, code derives the rest, and one record keeps both apart |
| [0004](0004-deterministic-checks-decide-routing.md) | Checks in code, not a model, decide what a person must look at |
| [0005](0005-local-models-with-fallback.md) | Models run on the user's machine, with a fallback, and a cloud model only ever sees synthetic documents |
| [0006](0006-durable-traceable-runs.md) | Every run survives a crash and can be traced, using only the app's own Postgres |
| [0008](0008-patient-data-protection.md) | Case data is protected where it must live, masked where it leaves, and removed with its document |
| [0009](0009-measured-evals.md) | The evals measure whether a wrong value reaches a reader |
| [0010](0010-staff-access-and-security.md) | Accounts are issued, sessions live on the server, and every query is scoped to its organisation |
| [0011](0011-clinician-review.md) | A person's correction is stored beside the model's reading, never over it |
| [0012](0012-shared-tool-layer.md) | One set of read-only tools serves repair, chat and MCP, and every answer carries its citation |
| [0014](0014-desktop-release.md) | The product is a Windows app that runs the whole system on one person's computer |
| [0017](0017-questions-on-a-patients-records.md) | The chat answers from the records only, and code checks every answer before it is shown |
| [0018](0018-domain-packs.md) | One core knows no domain, and each domain is a pack that plugs into it |
| [0019](0019-intellidocs-routing-filing-and-folders.md) | Code decides what a document is and whose it is, and asks a person when it isn't sure |

How the system behaves is on the [topic pages](../how-it-works.md), every check is on [Checks](../checks.md), the numbers are on [Eval results](../eval-results.md), and where document data lives is on [Where document data goes](../data-and-threats.md).

## How these records are kept

A decision gets a record when it is hard to reverse, had a real alternative, and shapes more than one part of the code. Anything smaller goes on a topic page, or in a comment beside the code.

- **One file per decision,** `00NN-<kebab-name>.md`, with a title that states the decision in a sentence, and its row in the table above.
- **The same parts in the same order:** the title, an `Accepted YYYY-MM-DD.` line, Context, Decision (at most seven numbered rules), Alternatives rejected, Consequences (ending in **Revisit when**), a Rationale where the decision needs one, and links to more.
- **At most 500 words before the Rationale.** Details, settings and eval results go on a topic page, which the record links to.
- **A Rationale is optional, and at most 700 words.** It answers five things in order: what made it hard, why the strongest alternative lost, the evidence, what changed along the way, and what it gives up. It may quote the few numbers that decided the matter, with a link to the full results, and it says so where a choice was a judgement and not a measurement. It is not a log: settings and dated amendments stay out.
- **A record says what holds now.** When a decision changes, its record is rewritten and its index row with it. The history is in git.
- **Code that follows a decision** says `See docs/adr/00NN-<name>.md` and states the rule in a sentence or two, so the code reads on its own.

`scripts/tests/test_adrs.py` checks the form, both lengths, the table above and every citation of a record.

## Merged records

Four numbers are retired. Their decisions live on in the records they belonged with:

| Was | Now in |
|---|---|
| 0007, pages built by code | [0001](0001-extract-and-display.md) |
| 0013, the choice of model, and no verification without a person | [0005](0005-local-models-with-fallback.md) and [0004](0004-deterministic-checks-decide-routing.md) |
| 0015, deleting, exporting, printing and the documents list | [0008](0008-patient-data-protection.md), [0001](0001-extract-and-display.md) and [0019](0019-intellidocs-routing-filing-and-folders.md) |
| 0016, updates from the app | [0014](0014-desktop-release.md) |
