# 0008. Patient data: protected where it must live, masked where it leaves, deleted with its document

- **Status:** Accepted, 2026-11-07 to 2026-11-13. Built; the Go backend's own database role (`intellidocs_api`) followed on 2026-11-14. Amended 2026-11-29 by [0014](0014-desktop-release.md): the schema now changes through numbered migrations in `db/migrations/`, since a desktop install keeps its data across releases. Amended 2026-11-29 by [0005](0005-local-models-with-fallback.md): a cloud model may see a synthetic document's page images as well as its text, and still never a real document's. Amended 2026-12-10 by [0019](0019-intellidocs-routing-filing-and-folders.md): patients became entity folders, so an exact copy is found across the organisation, and a purge is of a document, which also removes the chat questions that read it. Where each kind of data lives is mapped on the [data-flow page](../data-and-threats.md).

## Context

The product exists to show a clinician the patient's name, values and medicines, so the clinical tables hold patient data on purpose; masking them would break the app. But patient data had been reaching places it has no business in: validator findings and exception messages stored on telemetry rows, steps keeping second copies of records, checkpoints outliving their deleted documents. Five modules defaulted a missing database URL to a local superuser, and the AI service connected as the schema's owner.

## Decision

- **Synthetic data only.** The repository's dataset is fictional and real patient data must not be loaded. The schema is one hand-written file (`db/schema.sql`), and a development database is reset after a change (`reset_db`, local databases only, listing what it would delete unless given `--yes`). Until 2026-11-29 there were no migrations; since [0014](0014-desktop-release.md) each change also ships as a migration file, so an installed database is upgraded in place.
- **Every column and log field has a data class:** clinical, personal, secret, telemetry or safe (`observability/data_classes.py`). A test fails when one has none, and log fields may only be telemetry or safe.
- **Clinical stores are protected, not masked:** access control ([0010](0010-staff-access-and-security.md)), deletion with the document, least-privilege roles.
- **Telemetry is masked where it is written** (`observability/redact.py`): first the identifiers the run has seen (the expected patient, the printed name, ID and date of birth, and each part of a name), then patterns with a fixed shape (e-mail, Indian mobile, ABHA, Aadhaar, PAN, hospital and lab IDs). A name the model or a client made up (a tool, an argument or a key off the schema) is stored as `unknown`, since it can hold anything; the repair prompt still names the key. Applied to step findings and errors, run, job and summary errors, and by pattern to every log message.
- **Steps don't copy other stores' content.** Validate and render store a SHA-256 and size where they stored the record and page; transcribe and parse keep their output, the only copy of what the model produced in that run.
- **Data goes with its document.** Two triggers on `pipeline_runs` delete a run's checkpoints when the run ends and when it is deleted (as it is with its document), through one `SECURITY DEFINER` function; the worker also deletes the thread once the graph stops. A document deleted in the app is only hidden (see [0010](0010-staff-access-and-security.md)); purging its patient removes every row that names it. Every upload's SHA-256 is stored; a second upload of the same file for the same patient is accepted and named as a duplicate, and the summary counts it once, by a verified copy before an unread one (2026-11-24).
- **Settings fail closed.** One module (`scripts/src/settings.py`) reads the database URLs; only `INTELLIDOCS_ENV=dev` may fall back to the local development URLs, and anything else, including no `INTELLIDOCS_ENV`, fails at start-up.
- **Least-privilege roles.** The AI service connects as `intellidocs_ai` (`db/ai_service_role.sql`): it reads documents and writes their transcription, reads and writes processing state and its checkpoints, reads only the account columns the summary needs, and can't see emails, password hashes, sessions or setup tokens, delete application rows or alter tables. The Go API connects as `intellidocs_api` (`db/api_role.sql`): broader, but with no DDL, no hard delete of patients, documents or accounts, no change to audit rows, and nothing on the pipeline tables. Its one row lock on `organizations` became an advisory lock, so it needs no UPDATE there. The admin tools keep the owner.
- **Cloud models** get synthetic text only, never page images ([0005](0005-local-models-with-fallback.md); synthetic page images too since 2026-11-29, see the status).

## Alternatives rejected

- **Redact before the database.** The app's purpose is to show this data to the clinician.
- **A named-entity model for names in free text.** Weak on Indian names, and the run already knows the names that matter.
- **Periodic checkpoint clean-up.** Content would outlive its document for the interval; a trigger deletes it in the same transaction.
- **Refusing duplicate uploads.** A second copy can be deliberate; a flag leaves the choice with the user.
- **Defaults with documentation, or one shared application role.** The first fails open; the second gives the AI service what it never needs.
- **A migration tool.** A migration per change for data nobody needs to keep (rejected until the desktop release, whose data must be kept; [0014](0014-desktop-release.md) uses plain SQL files and a small runner instead of a tool).

## Consequences

- A leak test runs every dataset document and a wrong-patient upload through the graph and finds no dataset name, ID or date of birth in any log line or telemetry column; a test deletes a document and finds no row naming it in any schema, checkpoint blobs included.
- A name the run never saw, written in free text, isn't masked. Telemetry rows can be shown or shared without exposing a patient.
- Every schema change resets the development database, and adds a migration that upgrades an installed one ([0014](0014-desktop-release.md)).
- A new column means choosing its class; a new query by the AI service means a grant.

## What would change it

Real patient data, a cloud provider or free-text notes (pseudonymised identifiers, with the mapping kept apart); encryption at rest and the audit log for a deployment; a database whose data must outlive a schema change.
