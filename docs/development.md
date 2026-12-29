# Development

The layout of the repository, the frontend's design, changing the schema, the checks and tests, the synthetic datasets and the evals.

## Project structure

```
backend/
  cmd/server/            entry point: configuration, HTTP server
  cmd/intellidocsctl/         command line: organisations, accounts, setup and reset links, dev accounts, migrate
  cmd/desktop/           the Windows desktop launcher (intellidocs.exe): tray, status page, self-test
  cmd/releasekey/        makes the release signing key and signs a release's checksums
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
docs/evals/              one page per eval with its dated runs, and how to run the evals
packaging/windows/       the desktop installer: build script, PyInstaller spec, PostgreSQL fetch, licence texts, Inno Setup script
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
  evals/chat_cases.json     chat regression cases kept from development conversations (`python -m evals.chat_case` writes it with the first case; none is kept so far)
  evals/repair_cases.json    the repair eval's cases: one injected fault each (`python -m evals.repair_cases`)
  evals/finance/repair_cases.json  the finance pack's (`python -m evals.repair_cases --pack finance`)
  evals/finance/injection/  the finance pack's prompt-injection set (`python -m dataset.finance_injection`)
  evals/routing/             the routing eval set: every dataset document by reference plus bills, discharge summaries, phone photos, letters and contracts, each with its domain (`python -m dataset.routing`); and `heldout.json`, 30 more documents as page text that the rules, examples and thresholds are never tuned on (`python -m dataset.routing_heldout`); `cassettes/` and `reports/` hold the live routing eval's recorded vectors and scores
  evals/routing_faultcheck_baseline.json   the routing fault check's committed coverage and safe rates (its gate)
  evals/filing/cases.json    the filing fault check's cases: every printed patient and vendor name in the datasets, by entity, with written variants (`python -m dataset.filing`)
  evals/filing_faultcheck_baseline.json    the filing fault check's committed rates (its gate)
  evals/crosscheck_faultcheck_baseline.json  the cross-document fault check's scenarios (its gate)
  evals/replay_baseline.json  what both packs' end-to-end recordings score today, for each model, which CI's replay must match exactly
  evals/trajectory_baseline.json  how many questions the three chats' recordings pass and how they got to their answers (first tries, tool choice, refused and extra calls), held the same way
  evals/recordings.txt        reviewed file paths and request counts for the CI replay gate
  evals/stale_recordings.json  historical policy file, all exclusion lists must stay empty
  evals/history/             one small JSON per live eval run (counts only), compared between runs
  evals/reports/             the full report of every live eval run, under the same name as its history entry, and the first suite's progress notes (SUITE-PROGRESS.md)
  evals/cassettes/           recorded model replies, so an eval can be replayed without Ollama
  prompt/                    prompts: page transcription (img/), each pack's classify, parse per type, repair, summary overview and chat (medical/, finance/), and the chat over several patients and vendors (chat/)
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

The record itself is JSON with a `schema_version` of its own (`scripts/src/record/common.py`). Raise it when a field is removed, renamed, made required or changes meaning; a new optional field with a default needs no change, since every stored record still reads the same.

To apply the migrations by hand (as a superuser, since the role scripts create roles):

```bash
cd backend
DATABASE_URL=postgres://postgres:...@localhost:5432/intellidocs_copy go run ./cmd/intellidocsctl migrate --check   # list what is pending
DATABASE_URL=postgres://postgres:...@localhost:5432/intellidocs_copy go run ./cmd/intellidocsctl migrate
```

`migrate` works only on a database it built from empty; one loaded from `schema.sql` has no history and is refused.

## Checks and tests

The frontend's tests (`npm test`) use Node's own test runner on the functions in `src/record/`, with a synthetic record that a pytest test keeps valid against the record schema, on the design system's logic (`src/ui/`: sorting and the like, theme, tokens, tones) and the navigation rail (`src/shell/nav.js`), and on the request code (`src/api/request.js`: the CSRF header, the 401 and session-expiry events, review findings, with `fetch` stubbed), the login links (`src/auth/links.js`: where `?next=` may lead, the set-password token), what a 401 does (`src/auth/unauthorized.js`: a session check rather than a sign-out, one at a time), when an idle session ends (`src/auth/idle.js`), which pages each permission shows (`src/auth/permissions.js`), when a page reads its data again on coming back into view (`src/api/reload.js`), the audit log's date filter, the desktop app's launch token and notices, and the built app's content security policy.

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

The fault checks need no model and no database, and CI runs each of them (what they measure is in [Running the evals](evals/running.md#evals)):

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

**CI** ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) runs the same checks on GitHub Actions on each push to `main` and each pull request, with a Postgres service so the database tests run rather than skip. It adds Go's race detector (`go test -race`, which needs a C compiler, so the local command leaves it out; the Windows-only files aren't built on its Linux runner), the fault checks and `npm audit --omit=dev --audit-level=high`, which fails on a high or critical advisory in the frontend's runtime dependencies. A fourth job (`python -m evals.verify_recordings`) replays every file in the committed recording inventory ([`scripts/evals/recordings.txt`](../scripts/evals/recordings.txt)): each pack's end-to-end, injection, repair, chat, overview and MCP evals, the medical transcription and reasoning stages, the chat over several patients and vendors, and the routing eval. A file counts only when its run finishes and uses every recorded request; the job also asserts the routing decisions and holds both packs' end-to-end scores to [`replay_baseline.json`](../scripts/evals/replay_baseline.json) exactly, and the chats' passes and steps to [`trajectory_baseline.json`](../scripts/evals/trajectory_baseline.json) ([Running the evals](evals/running.md#evals)). It fails when a reply no longer matches its request, so a change to a prompt, or to the problems a repair is sent, needs a live run to re-record the replies (see [Limitations](limitations.md)). No job calls a model or holds a secret.

The synthetic datasets, the fault checks and the live evals, with how to run, record and replay them, are in [Running the evals](evals/running.md).
