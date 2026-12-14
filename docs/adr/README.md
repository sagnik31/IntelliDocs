# Architecture decision records

Why IntelliDocs is built the way it is: the decisions the rest of the design follows from. Each record gives its context, what was decided, the alternatives rejected, the consequences, and the evidence that would change it. Its status says when it was decided and whether all of it is built yet.

| # | Decision | Status |
|---|---|---|
| [0001](0001-extract-and-display.md) | Extract and display for hospital staff; never infer | Built |
| [0002](0002-two-model-steps.md) | Two model steps: transcribe each page, then parse it in parts | Built |
| [0003](0003-printed-and-derived-values.md) | Printed values from the model, derived values from code, in one versioned record | Built |
| [0004](0004-deterministic-checks-decide-routing.md) | Deterministic checks decide what a clinician must review | Built |
| [0005](0005-local-models-with-fallback.md) | Local models with a fallback and a circuit breaker; cloud only for synthetic documents | Built; superseded in part by 0019; amended 2026-12-13 (a stopped call is not a model failure) |
| [0006](0006-durable-traceable-runs.md) | Durable, traceable runs: LangGraph and a job queue in the application's Postgres | Built; amended 2026-11-30 (replay from the app), built; amended 2026-12-09 (one trace across the services, exported as spans), built; amended 2026-12-10 (metrics; traces in the app), built; amended 2026-12-13 (stopping a run, and cutting off its model call), built |
| [0007](0007-pages-built-by-code.md) | Document pages and the patient summary are built by code, with one checked model overview | Built |
| [0008](0008-patient-data-protection.md) | Patient data: protected where it must live, masked where it leaves, deleted with its document | Built; its no-migrations rule ended by 0014 |
| [0009](0009-measured-evals.md) | Evals measure the safety net, on a committed synthetic dataset, with honest uncertainty | Built; live suite run 2026-11-22, the MCP client eval 2026-12-11, a second round 2026-12-12, a third and fourth 2026-12-13; amended 2026-11-29 (run tiers, incremental live runs); amended 2026-12-12 (the unsafe-error limit read with its interval), 2026-12-14 (complete offline replay) |
| [0010](0010-staff-access-and-security.md) | Staff access: admin-issued accounts, server-side sessions, permissions in code, scope in SQL | Partly built (see its status); amended 2026-11-30 (any clinician deletes, patient delete, no idle timeout on the desktop), built; superseded in part by 0019 |
| [0011](0011-clinician-review.md) | Clinician review: confirm or correct beside the reading, never over it | Built; amended by 0013; amended 2026-11-30 (only flagged documents wait for a sign-off), built; amended 2026-12-07 (every domain pack), built; superseded in part by 0019 |
| [0012](0012-shared-tool-layer.md) | One read-only tool layer, used in-process and served over MCP through the API | Built; client eval run 2026-12-11, 2026-12-12 and 2026-12-13; the invoice client's fourth run 2026-12-13 passed 19 of 25 |
| [0013](0013-model-choice-after-the-first-live-evals.md) | `qwen3.5:4b` stays primary; `gemma4:e2b` falls back for reading and parsing only; no auto-verification until the safety gate passes | Accepted, 2026-11-23; built; noted 2026-11-30 that a document passing every check no longer waits for a sign-off (0011); amended 2026-12-12 (models chosen by comparison; 1% is the bar for auto-verification in a real deployment) |
| [0014](0014-desktop-release.md) | A Windows desktop release: the whole stack on the user's machine, one local user, real schema migrations | Accepted, 2026-11-29; built; amended 2026-11-30 (its own window, the desktop as the product, notifications, backups), built; amended 2026-12-01 (the workflow publishes, a new version every run); superseded in part by 0019 |
| [0015](0015-patient-records-on-the-desktop.md) | Patient records on the desktop: one list of every document, deleting hides, the MRN is optional, records can be exported | Accepted, 2026-11-30; built; amended 2026-12-07 (folders export too), built; superseded in part by 0019; amended 2026-12-13 (stop and process later; Select all, bulk delete and stop) |
| [0016](0016-updates-from-the-app.md) | Updates from the app: only when asked, from the published GitHub release, signed, backed up first | Accepted, 2026-12-01; built; a real update installed 2026-12-13; amended 2026-12-01 (the workflow publishes) and 2026-12-05 (the installer checked again before it starts) |
| [0017](0017-questions-on-a-patients-records.md) | Questions about a patient's records: answers from the records only, each cited and checked by code before it is shown | Accepted, 2026-12-04; built; amended 2026-12-05 (and by 0018); second live eval 2026-12-05 met all 4 targets, Experimental label removed; fourth 2026-12-13 67/67; superseded in part by 0019 |
| [0018](0018-domain-packs.md) | One agentic core with domain packs: medicine is one pack, finance the second | Accepted, 2026-12-05; confirmed by the owner 2026-12-13; built 2026-12-05; the finance pack run live in every eval round since 2026-12-11; the invoice pack renamed finance 2026-12-07; invoice review built 2026-12-07; superseded in part by 0019 |
| [0019](0019-intellidocs-routing-filing-and-folders.md) | IntelliDocs: documents routed by rules, filed into folders by name, and asked about by folder | Accepted, 2026-12-09, by the owner; built 2026-12-10; run live from 2026-12-11 |

Where document data lives, what goes online and the threats considered are on the [data-flow page](../data-and-threats.md).

## How these records are kept

- One file per decision, `00NN-<kebab-name>.md`, with Status, Context, Decision, Alternatives rejected, Consequences, and What would change it.
- Records hold decisions only, never plans or open work. A decision that changes is edited in place with its status saying what changed and when, or replaced by a new record that the old one names.
- Code that follows a decision says `See docs/adr/00NN-<name>.md`, and its comment also states the rule in a sentence or two, so the code reads on its own.
