# Architecture decision records

Why IntelliDocs is built the way it is: the decisions the rest of the design follows from. Each record gives its context, what was decided, the alternatives rejected, the consequences, and the evidence that would change it. The table gives each record's current state; the record's own Status line gives its dates and every amendment.

| # | Decision | Status |
|---|---|---|
| [0001](0001-extract-and-display.md) | Extract and display for hospital staff; never infer | Built |
| [0002](0002-two-model-steps.md) | Two model steps: transcribe each page, then parse it in parts | Built |
| [0003](0003-printed-and-derived-values.md) | Printed values from the model, derived values from code, in one versioned record | Built |
| [0004](0004-deterministic-checks-decide-routing.md) | Deterministic checks decide what a clinician must review | Built |
| [0005](0005-local-models-with-fallback.md) | Local models with a fallback and a circuit breaker; cloud only for synthetic documents | Built; amended 2026-12-13; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0006](0006-durable-traceable-runs.md) | Durable, traceable runs: LangGraph and a job queue in the application's Postgres | Built; amended 2026-12-13 |
| [0007](0007-pages-built-by-code.md) | Document pages and the patient summary are built by code, with one checked model overview | Built |
| [0008](0008-patient-data-protection.md) | Patient data: protected where it must live, masked where it leaves, deleted with its document | Built; its no-migrations rule ended by [0014](0014-desktop-release.md) |
| [0009](0009-measured-evals.md) | Evals measure the safety net, on a committed synthetic dataset, with honest uncertainty | Built; amended 2026-12-14 |
| [0010](0010-staff-access-and-security.md) | Staff access: admin-issued accounts, server-side sessions, permissions in code, scope in SQL | Partly built; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0011](0011-clinician-review.md) | Clinician review: confirm or correct beside the reading, never over it | Built; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0012](0012-shared-tool-layer.md) | One read-only tool layer, used in-process and served over MCP through the API | Built |
| [0013](0013-model-choice-after-the-first-live-evals.md) | `qwen3.5:4b` stays primary; `gemma4:e2b` falls back for reading and parsing only; no auto-verification until the safety gate passes | Built; amended 2026-12-12 |
| [0014](0014-desktop-release.md) | A Windows desktop release: the whole stack on the user's machine, one local user, real schema migrations | Built; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0015](0015-patient-records-on-the-desktop.md) | Patient records on the desktop: one list of every document, deleting hides, the MRN is optional, records can be exported | Built; amended 2026-12-13; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0016](0016-updates-from-the-app.md) | Updates from the app: only when asked, from the published GitHub release, signed, backed up first | Built; amended 2026-12-05 |
| [0017](0017-questions-on-a-patients-records.md) | Questions about a patient's records: answers from the records only, each cited and checked by code before it is shown | Built; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0018](0018-domain-packs.md) | One agentic core with domain packs: medicine is one pack, finance the second | Built; superseded in part by [0019](0019-intellidocs-routing-filing-and-folders.md) |
| [0019](0019-intellidocs-routing-filing-and-folders.md) | IntelliDocs: documents routed by rules, filed into folders by name, and asked about by folder | Built |

Where document data lives, what goes online and the threats considered are on the [data-flow page](../data-and-threats.md).

## How these records are kept

- One file per decision, `00NN-<kebab-name>.md`, with Status, Context, Decision, Alternatives rejected, Consequences, and What would change it.
- Records hold decisions only, never plans or open work. A decision that changes is edited in place with its status saying what changed and when, or replaced by a new record that the old one names.
- Code that follows a decision says `See docs/adr/00NN-<name>.md`, and its comment also states the rule in a sentence or two, so the code reads on its own.
