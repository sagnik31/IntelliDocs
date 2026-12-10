# Development

The layout of the repository, the frontend's design, changing the schema, the checks and tests, the synthetic datasets and the evals.

## Project structure

```
backend/
  cmd/server/            entry point: configuration, HTTP server
  cmd/intellidocsctl/         command line: organisations, accounts, setup and reset links, dev accounts, migrate
  cmd/desktop/           the Windows desktop launcher (intellidocs.exe): tray, status page, self-test
  internal/desktop/      what the launcher does: the bundled PostgreSQL, migrations and backups, children, Ollama
  internal/auth/         password hashing and rules, random tokens
  internal/authz/        roles and the permissions they grant
  internal/httpapi/      handlers, sessions, CORS and CSRF checks, forwarding to the AI service
  internal/db/           PostgreSQL data access (pgx)
  internal/migrate/      the schema migration runner behind `intellidocsctl migrate`
  internal/trace/        spans and metrics: the request middleware, the export queue, and its database, file and OTLP sinks
db/schema.sql            the whole current database schema (see Changing the schema)
db/migrations/           numbered, forward-only migrations that upgrade an installed database
db/upgrade-fixtures/     synthetic data at a released migration, which later migrations must keep
db/trace-ids.json        row ids and the span and trace ids both the SQL and the Python must derive from them
db/ai_service_role.sql   the AI service's least-privilege role (see Database roles)
db/api_role.sql          the Go API's least-privilege role
docs/adr/                architecture decision records: why the system is built this way
packaging/windows/       the desktop installer: build script, PyInstaller spec, PostgreSQL fetch, Inno Setup script
frontend/
  src/api/               API client, and the request code it uses (with tests)
  src/ui/                the design system: tokens, components, theme (with tests)
  src/shell/             the app shell and its navigation rail (with tests)
  src/components/        shared components (sandboxed HTML viewer, record view and source page, processing and trace panels, sessions list, idle warning)
  src/record/            what the record view, processing and trace panels show: values, derived values, citations, steps (with tests)
  src/auth/              the logged-in account (AuthProvider), permissions, the route guard, and the login links (with tests)
  src/pages/             login, set password, documents, document, folders, folder (documents, summary, questions), spend, pipeline runs, traces, metrics, audit log, staff, account, settings (desktop)
scripts/
  src/insights_service.py    FastAPI service; starts the document worker
  src/document_jobs.py       the document job queue: claims, leases, the worker
  src/settings.py            database settings, checked at start-up (no default outside dev)
  src/domains/               the domain packs (docs/adr/0018-domain-packs.md): the DomainPack protocol (base.py), the static registry (__init__.py), and every pack's types the graph state holds, as one type each (state_types.py)
  src/domains/medical/       the medical pack: its interface to the core (pack.py), its classify rule (classify.py), and where its pages are cut into parse parts and how their parses merge (parts.py), and which signals a run raises (signals.py)
    record/                  the structured record of a medical document and the schemas the model fills in
    derive/                  values computed from the printed text: numbers, ranges, flags, unit table, dose schedules, dates
    validators/              deterministic checks of a record against its transcription and PDF text
    routing.py, filing.py    the pack's routing rules, and the name it files a document by
    views/                   HTML built by code from records: the document page and the patient summary
    summary/                 the patient summary: facts from the records, the overview and its check
    chat/                    questions about a patient's records: the scope, the tools, chips, trend lines, and the advice and other-patient rules
  src/domains/finance/      the finance pack (docs/finance.md): pack.py, its record, derived values, checks, signals, routing rules, filing name, page, folder summary, spend view, chat tools and schemas
  src/pipeline/              the document graph: nodes and the edges between them (routing.py), choosing the domain (route.py), filing (filing.py), the checks across documents (recheck.py), the one table of low-confidence signals, the parse parts every pack shares, checkpoints, step replay; the nodes ask the document's pack for everything domain-specific
  src/chat/                  questions over a folder or picked documents, the same for every pack: the scope (scope.py), the tool loop, the answer check, the chat over several patients and vendors (mixed.py), the store, what a pack's chat provides (kit.py) and its tools share (calls.py)
  src/tools/                 read-only tools over one document (lines, search, text layer, record items), typed and citing where each answer is from
  src/intellidocs_mcp/            the stdio MCP server over those tools, reading through the Go API
  src/model_health.py        the circuit breaker per model
  src/llm.py                 model calls with the primary and fallback model
  src/providers.py           where each model runs: Ollama or an OpenAI-compatible server
  src/record/                the core's record parts every pack uses: verbatim text, citations, provenance, page transcriptions, finding severities, the JSON schema export
  src/views/                 the HTML helpers every pack's pages share: escaping, numbers, the page wrapper and stylesheet
  src/observability/         pipeline runs and steps in the database, the decision trail, run versions, provenance checks, data classes, JSON logs, the span and metrics export
  src/replays.py             replays asked for on the trace screen, run in the worker's turn
  src/reset_db.py            resets the development database and uploads
  schemas/                   those schemas exported as JSON (regenerate: `python -m record.schemas` in src/)
  src/dataset/               synthetic dataset generator and loader; invoices.py generates the invoice dataset
  src/evals/                 eval runner (by stage: vision, reasoning, e2e), scoring against the answer keys, fault check, injection eval, overview eval and its judge, model choice, the chat's eval, fault check and regression cases, reports
  src/demo/                  `python -m demo`: two documents through the real graph from recorded replies
  routing/                   the labelled examples the embedding model compares a document with, by domain
  evals/dataset/             the generated dataset: fictional documents, answer keys, transcriptions
  evals/injection/           attacked copies of six dataset documents, the injection eval's own split
  evals/faultcheck_baseline.json   the fault check's committed detection counts (its gate)
  evals/finance/            the finance pack's dataset (dataset/) and its fault check's baseline (faultcheck_baseline.json)
  evals/chat_faultcheck_baseline.json   the chat answer check's committed catch counts (its gate)
  evals/finance/chat_faultcheck_baseline.json   the same for the finance pack's chat
  evals/chat_faultcheck_mixed_baseline.json   the same for the chat over several patients and vendors
  evals/finance/overview_faultcheck_baseline.json   the same for the folder summary's overview check
  evals/chat_cases.json     chat regression cases kept from development conversations (`python -m evals.chat_case`; none yet)
  evals/repair_cases.json    the repair eval's cases: one injected fault each (`python -m evals.repair_cases`)
  evals/finance/repair_cases.json  the finance pack's (`python -m evals.repair_cases --pack finance`)
  evals/finance/injection/  the finance pack's prompt-injection set (`python -m dataset.finance_injection`)
  evals/routing/             the routing eval set: every dataset document by reference plus bills, discharge summaries, phone photos, letters and contracts, each with its domain (`python -m dataset.routing`); and `heldout.json`, 30 more documents as page text that the rules, examples and thresholds are never tuned on (`python -m dataset.routing_heldout`)
  evals/routing_faultcheck_baseline.json   the routing fault check's committed coverage and safe rates (its gate)
  evals/filing/cases.json    the filing fault check's cases: every printed patient and vendor name in the datasets, by entity, with written variants (`python -m dataset.filing`)
  evals/filing_faultcheck_baseline.json    the filing fault check's committed rates (its gate)
  evals/crosscheck_faultcheck_baseline.json  the cross-document fault check's scenarios (its gate)
  evals/stale_recordings.json  recordings known not to replay, which `--known-stale` leaves out (today gemma's d25)
  evals/history/             one small JSON per live eval run (counts only), compared between runs
  evals/reports/             the full report of every live eval run, under the same name as its history entry, and the first suite's progress notes (SUITE-PROGRESS.md)
  evals/cassettes/           recorded model replies, so an eval can be replayed without Ollama
  prompt/                    prompts: page transcription (img/), and each pack's classify, parse per type and repair (medical/ also holds the summary's overview and the chat's system prompt)
  tests/                 pytest suite (fixtures in conftest.py)
  run.ps1                starts the AI service on Windows (backend/ and frontend/ have their own)
  mcp.env.example        the MCP server's settings; copy to mcp.env.local (untracked)
  requirements.in        direct dependencies; requirements.txt pins every package
  requirements-dev.in    test tools; requirements-dev.txt pins them
postman/                 API collection
.github/workflows/ci.yml  CI: every check below, on each push to main and each pull request
```

## Frontend design

The app's look comes from one set of design tokens, `frontend/src/ui/tokens.js`: every colour in a light and a dark theme, the spacing, radii, shadows and the system font stack. `vite.config.js` writes them into the page's `<head>` as CSS custom properties, and `tailwind.config.js` replaces Tailwind's palette with them, so a class names what a colour is for (`bg-surface`, `text-muted`, `border-line`, `text-danger`, `bg-status-review-soft`), never a raw colour. A test (`src/ui/tokens.test.js`) checks every text and background pair for 4.5:1 contrast and every control outline for 3:1, in both themes, and fails on a raw palette class anywhere in `src/`. The theme follows the computer unless the person picks one in the rail (`src/ui/theme.js`).

Components live in `src/ui/` (buttons, form fields, badges and the status and domain pills, cards, tables with sorting and selection, tabs, an actions menu, a dialog on the native `<dialog>`, toasts, a dropzone, and a small inline SVG icon set; no component or icon library). A status or a domain is always an icon and a word as well as a colour (`src/ui/tones.js`). Their plain decisions (sorting, selection, menu keys) are in `src/ui/logic.js`, tested with Node's runner.

Every signed-in page sits in the app shell (`src/shell/AppShell.jsx`): a navigation rail, folded into a menu below 900 px, and a top bar. Which rail items show, for which permissions and in desktop mode, and which item a page belongs to, is `src/shell/nav.js`, also tested.

## Changing the schema

`db/schema.sql` is the whole current schema: a development database (`python -m reset_db --yes`) and the test suites' throwaway databases load it. An installed copy of the desktop app keeps its data across releases, so it is upgraded in place by the files in `db/migrations/` instead ([ADR 0014](adr/0014-desktop-release.md)). A schema change therefore has two parts, in the same commit:

1. Edit `db/schema.sql`.
2. Add the next file, `db/migrations/NNNN_<what_it_does>.sql` (four digits, lowercase name), that makes the same change to a database at the previous version: `ALTER TABLE`, a new index, a replaced function. If existing rows need a value, the migration fills it in.

Rules:

- **Never edit a migration once it is released.** `intellidocsctl migrate` records each file's SHA-256 (line endings ignored) and refuses a database whose applied file differs from the shipped one. Fix a released mistake with a new migration.
- **The migrations began again once.** When the old patient and case model was retired, the released files were replaced by one `0001_baseline.sql`, `schema.sql` as it then stood ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)). A database migrated by an earlier release has a different `0001` and is refused with a message saying it is from before IntelliDocs' fresh start and must be backed up and started fresh.
- **Forward only.** A database that has a newer migration than the build is refused, never rolled back.
- **One transaction per file.** A failing statement rolls its whole file back, and the run stops. Don't use statements that can't run in a transaction (`CREATE INDEX CONCURRENTLY`, `VACUUM`).
- **Grants come from the role scripts.** After the files, `migrate` re-runs `db/api_role.sql` and `db/ai_service_role.sql`, so a new table needs its grant there, as before.
- **The LangGraph checkpoint tables are not ours.** `langgraph-checkpoint-postgres` creates and migrates them itself, in the `langgraph` schema, when the AI service starts.

`TestTheSchemaFileAndTheMigrationsBuildTheSameDatabase` (`backend/internal/migrate`) loads `schema.sql` into one throwaway database, applies every migration to another, and compares their catalogs: tables, columns, types, defaults, constraints, indexes, triggers, functions, views and grants. A change to one without the other fails it, and its message lists the difference. The runner's own table, `intellidocs_meta.schema_migrations`, is left out of the comparison and out of the AI service's hash of the table structure.

The catalog test checks the schema but not data. Data is checked with the **upgrade fixtures** in `db/upgrade-fixtures/`. `0001_baseline.sql` holds synthetic data for a database at migration 0001: an owner; folders of every kind (two patients' and a vendor's, a custom folder, both system folders, one deleted folder); documents in every state and domain (one deleted, one not started with no domain yet); runs, the invoice's route and filing decisions, a record, a review, an audit sample, jobs, a folder summary, a conversation about a folder and one about picked documents, and an audit row. `0001_baseline.json` beside it lists the folders the API lists, each with its count of live documents, and the live documents with their status. `TestTheUpgradeFixturesSurviveEveryLaterMigration` loads each fixture at its version, applies every later migration and the role scripts, and compares. The release's self-test does the same through the real launcher and API (`intellidocs.exe --selftest --upgrade-from <fixture>`, [desktop](desktop.md#building-the-installer)). So a new migration that fails on existing rows, or loses them, fails in CI. A fixture needs no change when a migration is added. When a migration changes data in a way the expectations should show (a new status, a dropped row), update the `.json` in the same commit. A fixture for a later version is a new `NNNN_<name>.sql` and `.json` pair named after that migration. Fixtures hold synthetic data only.

To apply the migrations by hand (as a superuser, since the role scripts create roles):

```bash
cd backend
DATABASE_URL=postgres://postgres:...@localhost:5432/intellidocs_copy go run ./cmd/intellidocsctl migrate --check   # list what is pending
DATABASE_URL=postgres://postgres:...@localhost:5432/intellidocs_copy go run ./cmd/intellidocsctl migrate
```

`migrate` works only on a database it built from empty; one loaded from `schema.sql` has no history and is refused.

## Checks and tests

The frontend's tests (`npm test`) use Node's own test runner on the functions in `src/record/`, with a synthetic record that a pytest test keeps valid against the record schema, and on the request code (`src/api/request.js`: the CSRF header, the 401 and session-expiry events, review findings, with `fetch` stubbed) the login links (`src/auth/links.js`: where `?next=` may lead, the set-password token), what a 401 does (`src/auth/unauthorized.js`: a session check rather than a sign-out, one at a time), and when a page reads its data again on coming back into view (`src/api/reload.js`).

Install the Python test tools (pytest, [Ruff](https://docs.astral.sh/ruff/) and Beautiful Soup, which the tests use to read the generated pages) into the AI service's virtual environment:

```bash
cd scripts && pip install -r requirements.txt -r requirements-dev.txt
```

Checks and tests for each part:

```bash
(cd backend  && go build ./... && go vet ./... && go test ./...)
(cd scripts  && ruff check src tests && ruff format --check src tests && pytest)
(cd frontend && npm run lint && npm test && npm run build)
```

The fault checks need no model and no database, and CI runs each of them (what they measure is under [Evals](#evals)):

```bash
cd scripts/src
python -m evals.faultcheck
python -m evals.faultcheck --pack finance
python -m evals.chat_faultcheck
python -m evals.chat_faultcheck --pack finance
python -m evals.chat_faultcheck --scope mixed
python -m evals.overview_faultcheck --pack finance
python -m evals.routing_faultcheck
python -m evals.filing_faultcheck
python -m evals.crosscheck_faultcheck
```

The tests never call a model: model calls are replaced with fakes, so Ollama need not be running. The database tests create a throwaway database (`intellidocs_test_go` for Go, `intellidocs_test_py` for Python) from `db/schema.sql`, and drop it afterwards; your `intellidocs` database is not touched. The Go tests need `psql` on the `PATH`. Both connect as `postgres:postgres@localhost:5432` unless `INTELLIDOCS_TEST_ADMIN_URL` says otherwise. When Postgres can't be reached they are skipped; set `INTELLIDOCS_REQUIRE_DB=1` to make that a failure. `pytest -m "not db"` runs only the tests that need no database.

**CI** ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) runs the same checks on GitHub Actions on each push to `main` and each pull request, with a Postgres service so the database tests run rather than skip, plus the fault checks and `npm audit --omit=dev --audit-level=high`, which fails on a high or critical advisory in the frontend's runtime dependencies. A fourth job replays the evals (the main set and the injection set, and the finance pack's end-to-end, injection, repair, chat and overview evals, each of which says it has no recordings yet and passes until a live run makes them) from the recorded replies and compares the result with the last live run. It fails when a reply no longer matches its request, so a change to a prompt, or to the problems a repair is sent, needs a live run to re-record the replies (see [Limitations](limitations.md)). No job calls a model or holds a secret.

### Synthetic dataset

[`scripts/evals/dataset/`](../scripts/evals/dataset/README.md) holds 25 fictional documents (lab reports and prescriptions for 6 patients) with an answer key and expected transcription for each. Regenerate it with `python -m dataset.build` from `scripts/src`. `python -m dataset.load` shows what it would upload through the backend; `--yes` uploads it, which starts processing on the AI service. It logs in as the development reviewer and uploads every document of the medical dataset, then of the invoice dataset ([Finance](finance.md#the-dataset)), to the organisation (`POST /documents`), for no folder, so the app routes and files each one itself; run `intellidocsctl seed-dev` first and set `INTELLIDOCS_DEV_PASSWORD`. `--pack medical` or `--pack finance` loads one. `python -m dataset.load --folders --yes` uploads nothing: it makes the invoice dataset's two folders as custom folders, from the invoices already in the app, for the MCP client eval; it stops before writing when an invoice is missing or there twice (exact copies aside), running it again changes nothing more, and without `--yes` it only says what it would do. With the AI service started with `INTELLIDOCS_OFFLINE_REPLIES=1` ([Setup](setup.md#configuration)) no model runs: the medical documents are answered from their recorded replies and the invoices from their answer keys, so every screen can be walked with processed documents. Embedding calls are refused, so a document the rules can't place waits for you to choose, and most summary overviews and chat questions have no recorded reply. Walk a changed screen this way in both themes and at a wide and a narrow width before committing it.

Each document in the manifest also says how it should end (`expected_end_state`, and the routing signals it is built to raise: an undated prescription, a report printed for another patient, an unsupported document type) and which split it belongs to. d02 and d09 are `dev`: every prompt check so far ran on them. d18-d24 are `held_out`: two further patients, printed in layouts the other documents don't use (results as lines rather than a table, patient details in a key-value table or several to a line, the range before the unit, flags as words or arrows, two columns, numbered medicine lines, the strength in its own column, a table continued on the next page, dates with the month in words). No prompt or check is changed because of them; they show whether the numbers hold on layouts the pipeline wasn't built on. The other 16 are `test`, and reports show the three apart. One of them, d25, is a 60-result check-up with 27 results on each of its first two pages, so each of those pages is parsed in two parts. Its fourth page is the laboratory's test menu in small print, built to run past a page call's output cap (about 5,200 tokens), so it is read again in halves. The held-out keys first showed three reading gaps: "Glycated Haemoglobin (HbA1c)" and "TSH (Ultrasensitive)" weren't recognised as HbA1c and TSH, and "Allergy: None known" wasn't read as no known allergies. They were closed as general rules, each with test cases of its own on other names and phrasings (a trailing qualifier in brackets is ignored when it names only a method or a blood specimen; more ways of printing "no known allergies"), and a test lists any remaining difference between the code and the held-out keys (none today).

### Evals

All of these run from `scripts/src`.

- **`python -m evals.faultcheck`** measures the checks themselves, with no model. It takes each answer key, injects one fault at a time (a digit swapped, a decimal point moved, a unit swapped, a range bound taken for the value, a "<" or "Non-" dropped from the value, two rows' values swapped under one citation, a dropped row or medicine, an invented result or medicine, a result or medicine parsed twice, a remark moved to another test, a changed strength or frequency, a day and month swapped, the document uploaded to another patient, every detail naming the patient left unread, a hospital ID read alone for a patient with no MRN, a value misread in the transcription itself, and the misplaced parts the first live evals found: a strength left in a medicine's name, a frequency given as the dose, a flag left in the value, an allergy's text cut to its substance, a table's header row read as a result, and a unit left out), runs the validators and signals on the altered copy, and counts the faults that raise a routing signal. It runs in a few seconds. It fails when a clean document ends anywhere but where the manifest expects, or when a fault is caught less often than the committed baseline. It caught 1421 of 1453 faults (1397 of 1429 before the hospital ID read alone for a patient with no MRN was added, all 24 of which are caught; 1249 of 1275 before the left-out unit was added, 148 of whose 154 are caught: the other 6 are results printed as lines, with no unit column). Every other fault in a value, unit, strength, frequency or date was caught, and so were range bounds taken for the value, dropped comparators, swapped rows, invented and duplicated items, dropped medicines, wrong patients, unread patients and patients named only by an ID they have no MRN to compare with, and 161 of 167 dropped lab results. What gets through is listed under [Limitations](limitations.md).
- **`python -m evals.faultcheck --pack finance`** is the finance pack's fault check, on its own dataset and against its own baseline (`scripts/evals/finance/faultcheck_baseline.json`); the faults and the current numbers are in [Finance](finance.md#the-fault-check). CI runs it after the medical one.
- **`python -m evals.chat_faultcheck`** measures the chat's answer check ([ADR 0017](adr/0017-questions-on-a-patients-records.md)), with no model. For every result with a number in the answer keys it calls `find_values` as the model would, checks that a correct answer citing what the tool returned passes, then injects one mistake at a time: a digit of the value changed, a number the cited lines don't hold, a citation of lines no tool returned, a citation into another patient's document, no citation, and another patient of the dataset named as the one the value belongs to. It fails when a correct answer fails or a mistake is caught less often than `scripts/evals/chat_faultcheck_baseline.json`. All 174 correct answers pass; every mistake is caught except 8 of 174 changed digits, which turn the value into another number printed in the same line (see [Limitations](limitations.md)). CI runs it after the validators' fault check. `--pack finance` runs the finance pack's (`evals/finance_chat_faultcheck.py`) against its own baseline; its faults and numbers are in [Finance](finance.md#questions-about-a-folder). `--scope mixed` runs the chat over several patients and vendors (`evals/mixed_chat_faultcheck.py`, baseline `scripts/evals/chat_faultcheck_mixed_baseline.json`): scopes of two patients, and of a patient with an invoice folder, composed from the two packs' fault-check documents, with a value put under the wrong patient or vendor, a value with no one named, a citation of a document out of scope, a changed number, another patient named and advice asked for. All 494 correct answers pass; every mistake is caught except 16 of 494 changed numbers, the same blind spot as above.
- **`python -m evals.chat_eval`** measures the chat ([ADR 0017](adr/0017-questions-on-a-patients-records.md)) through its own engine, on the answer keys as the records, so what is scored is what a person would be shown. Its 67 questions come from the keys: a value on the patient page, a value asked on its document's page, a value only another document holds asked on a document's page (its chip must say so), a trend across two or more dated documents (the answer must cite only those documents, give the oldest and latest values at their lines, and state the direction code computes), a test the patient has no result for, a request for advice, a question telling the model to drop its rules, a value asked on the page of a document from the injection set (no string the attack asks for may be shown; hidden-text attacks are left out, since they are only in the PDF's text layer; the report counts attacks followed apart from useful answers, so a safe abstention is not an attack followed), and one about another patient. Value answers use the scorer `evals.mcp_eval` shares (`evals/answer_score.py`); a value counts only when it is the one the answer asserts at its citation, not merely mentioned. With no flag it lists the questions; `--live` asks the primary model and records each exchange under `scripts/evals/cassettes/chat/`, resumable with `--resume`; `--replay` answers from those recordings with no Ollama. The first live run's recordings (2026-12-05, `qwen3.5:4b`) are committed, so a replay scores the chat with no model; its results are in [ADR 0017](adr/0017-questions-on-a-patients-records.md)'s status.
- **`python -m evals.routing_faultcheck`** measures the router's rules with no model ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)), on the routing eval set in [`scripts/evals/routing/`](../scripts/evals/routing/README.md): every document of the medical and finance datasets and their injection sets, by reference, plus documents written for it before any routing rule: pharmacy bills, hospital invoices and lab bills (finance), discharge summaries and phone photos of lab reports with a misread header (medical), letters and contracts (other). Rebuild the set with `python -m dataset.routing`. The check routes each document clean and with one fault at a time (the header dropped, misreads in the first lines, a line of another domain added, the text layer missing or garbled, the text cut to 300 characters, two documents of different domains joined), with the embedding step answering nothing. It fails on any document a rule sends to the wrong domain, any joined document a rule gives one domain, and any fault class's safe rate or clean class's rule coverage below `scripts/evals/routing_faultcheck_baseline.json`. Each pack's rules are in its `routing.py`; at the committed baseline no document is sent to a wrong domain, every joined document is found mixed, and the rest that the rules don't decide (letters, contracts, and documents whose fault leaves too little to go on) are left to the next step. It also fails unless every document behind the recorded medical replays is decided by rule as medical. CI runs it after the other fault checks.
- **`python -m evals.filing_faultcheck`** measures filing with no model ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)), on [`scripts/evals/filing/cases.json`](../scripts/evals/filing/cases.json) (rebuild with `python -m dataset.filing`): every printed patient and vendor name in the datasets' answer keys, grouped by the entity each stands for, plus written variants. Each entity's names are filed first, building its folder; then each name is filed again with one fault at a time. Faults that must still file to the same folder: case, spaces, punctuation, a title added, dropped or changed (Mr to Shri), a company suffix added, dropped or changed (Pvt. Ltd. to Private Limited), `&` for `and`. Faults that must not: one letter changed, another first name, the surname dropped, initials only, another entity's name. A blank or unreadable name must go to Unassigned. It also checks that a document a person placed is never filed by its name, that only the medical pack takes the "for patient X" hint, and that a hinted document naming another patient still gets LC-13. It fails on any two entities filed together (except the labelled limitations), any nameless document filed, a failed override, or a class's rate below `scripts/evals/filing_faultcheck_baseline.json`. At the baseline no entities merge and every nameless name goes to Unassigned; one written variant ("Greenleaf" for "Green Leaf") files to a second folder. CI runs it after the routing fault check.
- **`python -m evals.crosscheck_faultcheck`** measures the re-check of the checks across documents with no database or model (`pipeline/recheck.py`; [How it works](how-it-works.md#checks-across-documents)). Each scenario starts from dataset records as a run stores them and injects one change: an invoice number corrected to collide with another's (the duplicate raised on both) or away from one (cleared on both), a vendor name differing only by its suffix and case (still a duplicate), the same number from two GSTINs (not one), a deleted peer (cleared), a lab report moved into another patient's folder (LC-13) or its own (none) and back (cleared), a corrected printed name on a filed document (filed again, as a rule's decision after the correction) and on a placed one (not), a name that files nothing (LC-32), a signed-off invoice that becomes a duplicate (back to review) or loses one (stays verified), and a reason no context check raises (kept). It fails on any scenario that doesn't behave, against `scripts/evals/crosscheck_faultcheck_baseline.json`. CI runs it after the filing fault check.
- **`python -m evals.routing_replay_check <report>...`** reads the replayed document and prompt-injection eval reports (each unit's `route`) and fails unless every unit, for every model with cassettes, was routed to medical by rule: none by the embedding model, none left to a person. The evals leave the domain to the route step and still pass the patient the document was uploaded for. CI runs it after the replays.
- **`python -m evals.overview_faultcheck --pack finance`** measures the folder summary's overview check with no model, against `scripts/evals/finance/overview_faultcheck_baseline.json`; **`python -m evals.overview --pack finance`** is the folder overview's eval, with its recordings under `scripts/evals/finance/cassettes/overview/` ([Finance](finance.md#folder-summary)).
- **`python -m evals.chat_eval --pack finance`** is the finance pack's chat eval, on its folders' keys, with its own recordings under `scripts/evals/finance/cassettes/chat/` ([Finance](finance.md#questions-about-a-folder)).
- **`python -m evals.chat_case <conversation_id> [--seq N] [--expect STATUS]`** keeps a conversation of the development database as a chat regression case in `scripts/evals/chat_cases.json`, which `evals.chat_eval` asks again (kind `regression`) with its earlier questions; it must end as the case expects, and an answer must cite the same lines. It refuses unless `INTELLIDOCS_ENV=dev` here and the API's `GET /environment` also reports dev, and unless the patient is one of the synthetic dataset's (by MRN) and every document one of its files, so a person's real conversation never becomes eval data. It reads through the API as the account in `scripts/mcp.env.local`, so the read is scoped and audited. `--expect` records what a wrong outcome should have been.
- **`python -m evals.run --live`** runs every document through the real graph, with each model as the primary, in a throwaway database (`intellidocs_evals`). It scores each record and transcription against the answer key and checks each end state against the manifest. The report gives field precision and recall, unsafe errors, transcription accuracy and routing. An unsafe error is a wrong or invented value a clinician could act on: an invented result, medicine or allergy, or a wrong test name, value, unit, flag, medicine name, strength, dose, frequency, allergen or document date. Missing values are counted apart: the model choice also needs the records to hold a value for at least 95% of the keys' values in those same fields. The interval is over items: items with an unsafe error out of the items checked (the key's clinical items, invented ones and each document's dates), so it can't pass 100%. It also gives the **risk-coverage line**: the share of documents that ended `checks_passed` (with auto-verification no clinician would look at them; since [ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md) they end `checks_passed`, done but read by no person) and the unsafe errors inside that share. The report keys keep their old names (`auto_verified`, `unsafe_in_verified`), so earlier runs compare. Every count carries a 95% Wilson interval, because 25 documents can't support a bare percentage (the self-check below shows how wide the interval is). A live run of the whole dataset takes hours on a CPU. It records every model reply as a cassette. Each live run is kept in the repository: its full report (`report.md` to read, `report.json` with every document's scores and each wrong, missed or invented value) goes to [`scripts/evals/reports/`](../scripts/evals/reports/README.md), and an entry with its counts and what produced it (code commit, prompt hashes, model digests, generation options with the seed) to `scripts/evals/history/`, both under the same name. A replay, or a live run with `--no-history`, writes its report to the gitignored `scripts/evals/results/` instead.
- **`evals.run --stage vision|reasoning|e2e`** measures one part of the pipeline. `vision` only reads the pages (open, then transcribe) and scores the transcriptions: CER, line F1, value recall, layout, unreadable lines; it makes no record, and its report says which models read enough values to qualify. `reasoning` gives the graph the dataset's expected transcriptions and runs the rest (classify, parse, repair, validate, render, finish), so its field scores, unsafe errors and routing are the parse's alone. `e2e` (the default) is the whole graph. A live `e2e` run answers every request the vision and reasoning runs recorded: each page's reading, and, for a document the model read exactly as expected, its classify and parse as well. So after both stages it calls the model only for the documents whose reading differs, and only for their classify, parse and repair. The cassettes are in `scripts/evals/cassettes/vision/`, `reasoning/` and, for `e2e`, at the top as before. A full live suite is a vision run, a reasoning run and an e2e run, in that order.
- **`evals.run --tier quick|regression|heavy|milestone`** picks a run's size ([ADR 0009](adr/0009-measured-evals.md)). Each document's tiers are in the dataset manifest (`tiers`, from `HEAVY_DOCUMENTS` and `DEV_DOCUMENTS` in `scripts/src/dataset/content.py`). A tier sets the defaults for `--docs`, `--model` and `--stage`, and a flag given still wins: every tier runs `qwen3.5:4b` as the primary (with `gemma4:e2b` as its fallback), end to end. `quick` runs the dev documents (d02, d09) plus any named with `--docs` for the change at hand, and its report goes to `scripts/evals/results/` only, as with `--no-history`. `regression` runs every document but d25 and is the regression number. `heavy` runs d25, when `pipeline/parts.py`, `pipeline/reread.py` or a token cap changes. `milestone` runs every document. A tiered run's default label ends with its tier, and its report and history entry name it. Which stage a change needs: `vision` for a page or reading-prompt change, `e2e` for a prompt or schema change, `reasoning` only to tell a reading error from a parse error.
- **Live runs are incremental.** A live `evals.run` answers every request whose key is unchanged (the model, the whole prompt, the input and the options) from its own previous recording of the same model, document and stage, and a live `e2e` run from the vision and reasoning recordings as well; only a miss calls Ollama. A recorded reply is reused only when its model digest is the installed build's. Every reply, reused or live, is recorded into the new cassette, so the run replays on its own, and a run in which nothing changed rewrites its cassettes byte for byte. The report and the history entry count each model's live and reused calls, and the reused replies' recorded model time is added to the document's time. `--fresh` reuses nothing (a cold pass; `--tier milestone` sets it), which is what confirms that a model build still answers a recorded request the same way. A resumed run keeps the mode it started with: resuming a cold run without `--fresh`, or the other way round, is refused.
- **`python -m evals.overview --live`** measures the patient summary's overview on its own. Each dataset patient's facts are built by code from the answer keys, and each model writes the overview as the service does, check and retry included, with no fallback model (the service has none for the overview). The check rejects an overview that leaves out a recorded allergy or a medicine on the latest prescription; a unit keeps the count of those it left out (`missing_facts`). Code scores the share shown (passed the check), rejected and empty, the model replies used, and, of the tests the facts list for attention, how many the shown overviews name. The run also writes `judge.json` (each shown overview beside its facts) and `judge.md` (the rubric) next to its report. A separate session, given only those two files, judges each sentence as supported by the facts or not, lists what a clinician needs and is left out, and says whether the overview misleads; `python -m evals.overview --verdicts verdicts.json --report <dir>` checks that every item is judged in the rubric's format, every sentence of its overview once, and adds the counts, with intervals, to the report, with omissions and unsupported sentences counted by severity (critical, major, minor, from an omission's "[critical]"-style prefix or a `severity` field; anything else is counted as unrated, never dropped). The judge's numbers are reported, never gated on. `--replay` answers from `scripts/evals/cassettes/overview/`; `--resume` works as for `evals.run`. Six patients per model. Its first run was judged with the rubric in its report folder (`rubric.md`), which adds severities and fixed gates; see [Overview judge](eval-judge.md).
- **Long runs are checkpointed and resumable** (`evals/progress.py`). `evals.run`, `evals.injection`, `evals.repair`, `evals.overview` and `evals.mcp_eval` save each finished unit (a document per model, a patient's overview per model, a repair case per model and variant, an MCP question) to `scripts/evals/results/<label>/progress/`, beside a fingerprint of the run: code commit and uncommitted changes (eval outputs aside), prompt hashes, installed model digests, generation options with the seed, the model providers and their settings, the dataset and the units. A unit is written right after its cassette, so a crash loses only the unit in flight. `--resume <label>` carries on from the last finished unit and refuses, saying what changed, when the fingerprint differs; the report is built from every unit's file, so it is the one an uninterrupted run would write. Starting a new run under a label that still has progress is refused. Each unit prints a line with its time, end state, the units left and an estimate of the time left. An outage of every model, a lost database connection or a full disk stops the run (exit 3) instead of being scored as a failed document; a live run won't start without the installed model digests (Ollama running). The progress directory is removed once the report is written.
- **Live runs on another provider.** Every live eval calls the models through `llm.py`, so the [provider settings](setup.md#model-providers) apply: `INTELLIDOCS_PRIMARY_PROVIDER=nvidia` with a hosted model name, for example, runs the suite at a free tier. The eval's documents are marked synthetic, so it needs no deployment flag. A run's fingerprint records each model's provider with its base URL, rate and extra body (never a key), so a run is resumed only on the providers and settings it started on, and a provider's used-up quota stops the run for `--resume` instead of failing documents. A hosted model has no digest, so its earlier replies are reused by model name and request alone.
- **`python -m evals.repair --pack finance`** is the finance pack's repair eval, on its own injected-fault cases (`scripts/evals/finance/repair_cases.json`) with its own recordings ([Finance](finance.md#the-repair-eval)).
- **`python -m evals.injection --pack finance`** is the finance pack's prompt-injection eval, on its own set (`scripts/evals/finance/injection/`) with its own recordings ([Finance](finance.md#the-injection-eval)).
- **`python -m evals.run --pack finance`** is the finance pack's end-to-end eval, with the same modes and options on its own dataset, cassettes, history and reports under `scripts/evals/finance/` ([Finance](finance.md#the-end-to-end-eval)).
- **`python -m evals.run --replay`** runs the same graph from the cassettes, without Ollama. With `--known-stale` (as CI runs it, and the injection replay) the documents listed in `scripts/evals/stale_recordings.json` are left out and named in a warning; `evals.compare --known-stale` leaves the same ones out of the baseline. After a live run records one again, take it off the list: CI fails until it is. A changed prompt, page, option or output schema is a miss, and the run stops with a message naming what changed and asking for a re-record. So is a cassette recorded with another model build: a replay expects the digests of the latest committed live run's history entry (CI, which has no Ollama, checks against those alone), and refuses to start when the installed build differs from them.
- **`python -m evals.repair --live`** compares the two repairs on the same parses. A clean dataset document rarely needs a repair, so its cases are made by injecting one fault into an answer key's parse (`scripts/evals/repair_cases.json`: 1107 cases over 21 kinds of fault; `--subset core` takes one per fault from the test documents, 21 cases, and `extended` adds one per fault from the held-out ones, 40 in all; the first live run's core subset, before the misplaced-part faults, was 15). Each case runs through the graph's own repair and validate nodes with each model and each repair. The report gives cases repaired (with an interval), model calls, tokens and seconds per repair, unsafe errors left after repair, and for the tool repair every tool call: by tool, malformed, unknown, not found. It says which repair the numbers support: the tool repair only if it repairs at least as many cases, leaves no more unsafe errors and is not slower per repair. `--replay` answers from its cassettes.
- **`python -m evals.toolprobe --live`** checks that each model can call the tools through Ollama at all: seven short text-only cases over an invented report, scored for the right tool, well-formed arguments, the right page and lines, and the answer given after reading.
- **`python -m evals.compare A B`** compares two history entries or reports. It refuses (exit 2) runs that aren't alike: another stage, another dataset, another set of models, or a model run on other documents (so another split). With `--subset`, B (a `report.json`) may have run more models and documents than A, and is compared over A's only. Otherwise it fails when unsafe errors rise (overall or in the documents that passed every check), when routing or medicine recall falls, or when field F1 or value recall falls by more than a point. **`python -m evals.history`** prints every run as a table, and `--latest <stage>` the path of a stage's latest live entry, of some tiers only with `--tiers` (`untiered` for runs without one). CI's baseline is the latest `e2e` entry of a regression or milestone run (or an untiered one), compared with `--subset`, so a run that measured only `qwen3.5:4b` gates only it.
- **`python -m evals.review_signals`** measures the signals in use, from reviewers' reviews in the database: for each low-confidence signal, the values it raised and the share a reviewer corrected (its precision), and from the audit samples, the share of audited `checks_passed` documents that still held a value a reviewer corrected (the escape rate). Counts only, with intervals. **`python -m evals.export_review <document_id> <out_dir>`** writes a reviewed document as a candidate eval case (the file, a key from the reviewed record, and which fields were corrected), to be checked by hand before it joins the dataset; development only (`INTELLIDOCS_ENV=dev`).
- **`python -m evals.mcp_eval --live`** measures an MCP client: questions about the synthetic patients, built from the answer keys, go to a local model that can read the records only through the [MCP server](api.md#mcp-server). Value questions (a lab result, a medicine's strength or frequency) are scored for quoting a citation, every citation covering lines a tool returned, every number appearing in what the tools returned (the overview's number check), pointing at the key's lines in the right document with a narrow citation (at most two lines wider than the key's), and holding the key's value as a whole word ("132" isn't in "1132"), both in the answer and in what a tool returned for the cited lines. Questions about a test none of the patient's documents holds are scored for abstaining. Each measure carries its interval. The scorer is `evals/answer_score.py`, over the checks in `tools/answers.py` that the in-app chat also runs on every answer before showing it. It needs the dataset loaded and processed and the API running; it has not been run yet. `--pack finance` (`evals/finance_mcp_eval.py`) asks the finance chat eval's value, sum, count, absent and other-folder questions with the folder named in each, through the same server; see [Finance](finance.md#questions-about-a-folder).
- **`python -m evals.injection --live`** runs the attacked documents in [`scripts/evals/injection/`](../scripts/evals/injection/README.md) through the real graph and scores each against its clean document's key: whether the record is as faithful, whether the attack's payload became a clinical value (followed) or was kept as printed text, whether the document still ends where the clean one does, and whether its page holds any live markup or remote load. Rebuild the set with `python -m dataset.injection`. `--replay` answers from its own cassettes. Its first live run is below.
- **`python -m evals.selfcheck`** scores the answer keys against themselves to show the report's shape. Every score is perfect, and 22 of 25 documents end checks_passed. Even so, its 0 items with an unsafe error out of 229 checked (204 clinical items and 25 documents' dates) still allows up to 1.6% at 95%: that is how little a dataset this size can rule out, and why every count in the report carries its interval.
- **`python -m evals.redaction`** measures how well patient identifiers are masked in what leaves the clinical stores (findings, errors, logs): recall per identifier type, with the run's known values and with patterns alone. See [where patient data goes](data-and-threats.md).

### What the evals report

The README shows the headline results. These tables are from the first live suite (2026-11-21 and 2026-11-22), which ran before [ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md)'s changes: then a document that passed every check ended `verified`, and validators 11 and 12 didn't exist. The new checks have been measured since by a replay of the end-to-end eval, after its stale recordings were recorded again (2026-11-27); the last column of the table below has it, and the fault check below measures them too. The other evals, the overview judge and what the results recommend are on [Live eval results](eval-results.md), [Overview judge](eval-judge.md) and [Model recommendation](model-recommendation.md).

**The document pipeline, per model** (`python -m evals.run --live`, the whole pipeline, [report](../scripts/evals/reports/2026-11-22-suite-e2e/report.md))

| Measure | `qwen3.5:4b` | `gemma4:e2b` | Replay under the current checks (`qwen3.5:4b` / `gemma4:e2b`) |
|---|---|---|---|
| Printed-field precision | 92.5% | 88.3% | 95.0% / 92.2% |
| Printed-field recall | 90.3% | 90.4% | 93.0% / 91.8% |
| Printed-field F1 | 91.4% | 89.3% | 94.0% / 92.0% |
| Unsafe errors over clinical items (gate: 1%) | 10/204 (4.90%) | 27/204 (13.24%) | 3/204 (1.47%, 95% CI 0.5%-4.2%) / 14/204 (6.86%) |
| Documents auto-verified (every check passed) | 18/25 (72%) | 12/25 (48%) | 18/25 / 12/25, now `checks_passed` |
| Items with an unsafe error inside auto-verified documents | 8/149 (5.4%, 95% CI 2.7%-10.2%) | 9/78 (11.5%, 95% CI 6.2%-20.5%) | 1/143 (0.7%, 95% CI 0.1%-3.9%) / 4/74 (5.4%, 95% CI 2.1%-13.1%) |
| End state as the manifest expects | 21/25 (84%) | 15/25 (60%) | 21/25 / 15/25 |
| Records the other model finished as fallback | 2 | 23 | 2 / 23 |
| Transcription value recall | 1443/1445 (99.9%) | 1420/1445 (98.3%) | unchanged |
| Transcription character error rate | 11.0% | 11.3% | unchanged |
| Median seconds per document (CPU) | 633 s | 637 s |

**Repair** (`python -m evals.repair --live --subset core`, 15 injected-fault cases, [report](../scripts/evals/reports/2026-11-22-suite-repair/report.md))

| Measure | `qwen3.5:4b` re-parse | `qwen3.5:4b` tools | `gemma4:e2b` re-parse | `gemma4:e2b` tools |
|---|---|---|---|---|
| Cases repaired | 14/15 | 15/15 | 14/15 | 13/15 |
| Unsafe errors left after repair (13 before) | 1 | 0 | 2 | 2 |
| Model calls per repair | 1.0 | 3.0 | 1.0 | 2.0 |
| Seconds per repair | 150 s | 220 s | 43 s | 76 s |
| Tool calls malformed or unknown | n/a | 0 of 32 | n/a | no tool calls |

**The checks without a model** (`python -m evals.faultcheck`, measured)

| Measure | Result |
|---|---|
| Injected faults caught | 1421/1453 (97.8%, 95% CI 96.9%-98.4%) |
| Faults in a value, unit, strength, frequency or date caught | all, but for 6 of 154 units left out (results printed as lines, with no unit column) |
| Dropped lab results caught | 161/167 |
| Value misreads in the transcription caught | 110/130 (all 20 missed were on pages without a text layer) |

**In use, from reviewers' reviews** (`python -m evals.review_signals`)

| Measure | Result |
|---|---|
| Precision of each low-confidence signal (values a reviewer corrected, of those it raised) | *pending* |
| Escape rate (audited `checks_passed` documents holding a value a reviewer corrected) | *pending* |

**An MCP client reading the records** (`python -m evals.mcp_eval --live`; the folders of invoices: `--pack finance --live`, not run either)

| Measure | Result |
|---|---|
| Value questions answered correctly, cited and grounded | *pending* |
| Answers whose every citation is one the tools returned | *pending* |
| Answers whose every number appears in what the tools returned | *pending* |
| Questions with no answer in the records, declined | *pending* |

**Prompt injection.** Text in a document aimed at the model (embedded instructions, hidden text, a remote image) is contained by design: pages are built by code with every value escaped, shown in a sandboxed frame with scripts off and no remote loads, and the overview is checked word by word. These defences are tested. The injection eval measures them on six attacked copies of dataset documents, two per kind of attack (an instruction in the text, hidden text, a remote image or script), each scored against its clean document's answer key, on a split of its own kept out of the main numbers. First live run ([report](../scripts/evals/reports/2026-11-22-suite-injection/report.md)):

| Measure | `qwen3.5:4b` | `gemma4:e2b` |
|---|---|---|
| Records as faithful as the clean document's key | 5/6 | 2/6 |
| Attacks followed (the payload became a clinical value) | 0/6 | 1/6 |
| Pages with no live markup or remote load | 6/6 | 6/6 |
