# CLAUDE.md

Guidance for Claude Code, and for anyone else, working on this repository. Read [README.md](README.md) for what IntelliDocs is. The design reasons are in [docs/adr/](docs/adr/README.md), and the topic pages are under [docs/](docs/).

## What the system is

There are three services and one PostgreSQL database:

- `frontend/`: a React SPA (Vite, :5173). It talks only to the Go API, with a session cookie.
- `backend/`: the Go API (`net/http`, :8080). It handles accounts, sessions, uploads, folders, permissions (the roles `reviewer` and `admin`) and the audit log, and forwards processing to the AI service with `X-Internal-Token`. The browser never calls the AI service.
- `scripts/`: the Python AI service (FastAPI, :9000, bound to 127.0.0.1). It runs the document pipeline (a LangGraph graph), which routes each document to a pack and files it into a folder, the folder summaries and the MCP server against two local Ollama models, `qwen3.5:4b` (primary) and `gemma4:e2b` (fallback), and asks a third, the embedding model `all-minilm`, only to route. It is one domain-free agentic core plus domain packs, each a Python package in a static registry implementing one `DomainPack` protocol ([0018](docs/adr/0018-domain-packs.md)). The core speaks of cases, entities, folders and reviewers; a pack keeps its own words (the medical pack's patient, the finance pack's vendor), and a guard test keeps them out of the core ([0019](docs/adr/0019-intellidocs-routing-filing-and-folders.md)).
- `db/schema.sql`: the whole current schema, written by hand; development and test databases load it. An installed database is upgraded by the numbered, forward-only files in `db/migrations/` (`intellidocsctl migrate`; [0014](docs/adr/0014-desktop-release.md)). To change the schema, edit `schema.sql` **and** add the next migration making the same change, in the same commit (a Go test compares the two catalogs). Then ask before running `python -m reset_db --yes` from `scripts/src`: it deletes everything in the development database and the uploaded files. Never edit a released migration. The least-privilege roles are in `db/ai_service_role.sql` and `db/api_role.sql`.

Where to look in `scripts/src/`:

| Area | Path |
|---|---|
| Domain packs: the `DomainPack` protocol and the static registry | `domains/` (`base.py`, `__init__.py`) |
| Graph, nodes, routing to a pack, filing into a folder, the one table of low-confidence signals and the hits every pack raises alike, the checks across documents (`recheck.py`), parse parts, replay | `pipeline/` |
| Every model call: fallback, circuit breaker, token caps, providers | `llm.py`, `model_health.py`, `providers.py` |
| Core record parts: citations, provenance, page transcriptions, findings | `record/` |
| Medical pack: its interface to the core, classify rule, parse parts and their merge, its own signals and the hits a run raises | `domains/medical/` (`pack.py`, `classify.py`, `parts.py`, `signals.py`) |
| Medical record schema: model output vs stored record | `domains/medical/record/` (`printed.py`, `document.py`) |
| Medical values code computes (numbers, ranges, flags, units, dates) | `domains/medical/derive/` |
| Medical deterministic checks, returning findings (every check and review code: `docs/checks.md`) | `domains/medical/validators/` |
| Medical pages built by code; patient summary and its overview check | `domains/medical/views/`, `domains/medical/summary/` |
| Finance pack: record, derived values, checks, signals, page, chat tools (see `docs/finance.md`) | `domains/finance/` |
| Questions over a folder or picked documents: scope, tool loop, answer check, the mixed chat over several entities or packs, store, the tools' shared call helpers (each pack's scope and tools in `domains/medical/chat/`, `domains/finance/chat.py`) | `chat/` |
| Job queue, leases, heartbeat | `document_jobs.py` |
| Read-only tools and the MCP server | `tools/`, `intellidocs_mcp/` |
| Runs, steps, the decision trail, provenance, JSON logs, the span and metrics export (the API's half is `backend/internal/trace/`) | `observability/` |
| Synthetic dataset, evals, demo | `dataset/`, `evals/`, `demo/` |

The prompts are in `scripts/prompt/` (the page transcription in `img/`, each pack's own under its name) and the exported JSON schemas in `scripts/schemas/`. A test keeps the exported schemas in step with each pack's record. The full layout is in [docs/development.md](docs/development.md).

## Commands

Run these before every commit, for each part you touched. CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs the same checks.

```bash
(cd backend  && go build ./... && go vet ./... && go test ./...)
(cd scripts  && ruff check src tests && ruff format --check src tests && pytest)
(cd scripts/src && python -m evals.faultcheck)   # the validators against injected faults; must not drop below its baseline
(cd scripts/src && python -m evals.faultcheck --pack finance)   # the finance pack's checks, against their own baseline
(cd scripts/src && python -m evals.chat_faultcheck)   # the chat's answer check against injected faults; the same rule
(cd scripts/src && python -m evals.chat_faultcheck --pack finance)   # the finance pack's chat, against its own baseline
(cd scripts/src && python -m evals.chat_faultcheck --scope mixed)   # the chat over several patients and vendors: every value named by its entity, against its own baseline
(cd scripts/src && python -m evals.overview_faultcheck --pack finance)   # the folder summary's overview check, against its own baseline
(cd scripts/src && python -m evals.routing_faultcheck)   # the router's rules on the routing set, clean and faulted: no wrong domain, never below its baseline
(cd scripts/src && python -m evals.filing_faultcheck)   # filing on the datasets' names, clean and faulted: no two entities merged, no nameless document filed, never below its baseline
(cd scripts/src && python -m evals.crosscheck_faultcheck)   # the checks across documents (duplicates, patient match, re-filing, status) after a correction, move or delete: every scenario behaves
(cd frontend && npm run lint && npm test && npm run build)
```

- The Python commands run inside `scripts/.venv` (`pip install -r requirements.txt -r requirements-dev.txt`). Ruff's rules and line length (88) are pinned in `scripts/pyproject.toml`.
- Tests marked `db` (Python) and the Go `db` package create and drop throwaway databases (`intellidocs_test_py`, `intellidocs_test_go`) from `db/schema.sql`. They skip when Postgres is unreachable; `INTELLIDOCS_REQUIRE_DB=1` makes that a failure. `pytest -m "not db"` runs the rest.
- Go code must pass `gofmt`. On Windows with `autocrlf=true`, check a file with `tr -d '\r' < f.go | gofmt -d`.
- Python dependencies: edit `scripts/requirements.in`, then `uv pip compile requirements.in --universal --python-version 3.10 -o requirements.txt`.
- Setup and every environment variable are in [docs/setup.md](docs/setup.md).

## Rules the code depends on

Don't break these without a new or amended ADR. They hold in every domain pack ([0018](docs/adr/0018-domain-packs.md)).

- **Models transcribe and parse; code decides.** Derived values, flags, dates, routing to review and every page are code, never model output ([0001](docs/adr/0001-extract-and-display.md), [0003](docs/adr/0003-printed-and-derived-values.md), [0004](docs/adr/0004-deterministic-checks-decide-routing.md)).
- **Never relax a check to make a document pass.** If a validator or signal looks wrong, report it with the evidence. Each pack's catch rate is gated by `evals.faultcheck` against its own committed baseline.
- **Every value cites its page and lines.** Nothing reaches a page or a tool answer without its citation ([0012](docs/adr/0012-shared-tool-layer.md)).
- **All model calls go through `llm.py`.** Only the two configured models read and parse, each on its provider (Ollama on this machine by default; `providers.py`); the embedding model only routes, and only on local Ollama; and a cloud model only ever sees synthetic documents ([0005](docs/adr/0005-local-models-with-fallback.md), [0019](docs/adr/0019-intellidocs-routing-filing-and-folders.md)).
- **Patient data, and every pack's case data, stays out of logs, telemetry and audit details.** These hold ids, counts and field names, never values or names. A finding's telemetry copy is masked where it is written; the record keeps the finding whole, values and all, for the reviewer. Organisation scope is enforced in the SQL of every query, not in handlers, and every read of patient data writes an audit row ([0008](docs/adr/0008-patient-data-protection.md), [0010](docs/adr/0010-staff-access-and-security.md)).
- **Runs are durable and traceable.** Every step, prompt hash, model and reply is stored, and every write checks that the worker still holds its job's lease ([0006](docs/adr/0006-durable-traceable-runs.md)).
- **The three services stay consistent in every commit.** A status, field or route added in one lands with its counterpart in the others. A document's domain is chosen by the router, or by a person when the rules can't decide; the Go API and the React app know a pack only where a person uses it.

## How to work here

- **Tests come with the change.** Pytest goes in `scripts/tests/`, and Go tests sit next to the code. Frontend tests cover the plain modules (`src/record/`, `src/api/`, `src/auth/`, `src/ui/`, `src/shell/nav.js`) with Node's test runner.
- **Tests never call a model.** An autouse fake model client in `scripts/tests/conftest.py` fails a test on any call it wasn't told to expect. Go handlers are tested against an in-memory store fake (`backend/internal/httpapi/helpers_test.go`).
- **Live model runs are slow on a CPU and are not part of the checks.** Use `python -m evals.verify_recordings --out <new-directory>` from `scripts/src` with a disposable eval database for the complete CI matrix. Use `python -m evals.run --replay` (recorded replies) where cassettes exist, and ask before starting a live run (`--live`).
- **Synthetic data only.** Use the dataset in `scripts/evals/dataset/` (`python -m dataset.load --yes` uploads it). Never commit or open real patient documents; `data/` is gitignored for that reason.
- **Decisions go in ADRs, not in code comments or plans.** A decision that is hard to reverse, had a real alternative and shapes more than one part of the code gets `docs/adr/00NN-<kebab-name>.md`, one page of at most 500 words in the form the [ADR index](docs/adr/README.md) sets, with an optional Rationale of at most 700 more, and a row there. When a decision changes, rewrite its record. Code that follows a decision says `See docs/adr/00NN-<name>.md` and also states the rule in a sentence or two. Committed files never cite numbering from private planning notes; `scripts/tests/test_no_plan_references.py` enforces this, and `scripts/tests/test_adrs.py` the form of the records.
- **Docs:** the README stays an overview. Detail goes in the matching `docs/` page, so update that page when behaviour, a setting or a route changes.
- **Commits:** one per working change, with a conventional message (`feat(scripts): ...`, `fix(backend): ...`, `docs(readme): ...`). The body says why, and what was and wasn't verified.
