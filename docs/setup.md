# Setup and configuration

How to run IntelliDocs on your own machine, what each setting does, and the database roles to use outside development.

This page is for running IntelliDocs from a checkout. To use it on one Windows computer without setting anything up, install the [Windows desktop app](desktop.md) instead; its launcher sets every setting below itself.

## Getting started

### Prerequisites

| Tool | Version | Notes |
|---|---|---|
| [Go](https://go.dev/dl/) | 1.25+ | |
| [Node.js](https://nodejs.org/) | 22+ | includes npm |
| [Python](https://www.python.org/downloads/) | 3.10+ | |
| [PostgreSQL](https://www.postgresql.org/download/) | 17+ | the examples assume user `postgres`, password `postgres` |
| [Ollama](https://ollama.com/download) | 0.30.9+ | the three models need about 8 GB of disk; they run on a CPU, but a GPU is much faster |

### 1. Clone the repository

```bash
git clone https://github.com/sagnik31/intellidocs.git
cd intellidocs
```

### 2. Create the database

```bash
createdb -U postgres intellidocs
psql -U postgres -d intellidocs -f db/schema.sql
```

The whole current schema is in `db/schema.sql`. A development database holds synthetic data only, so it is rebuilt rather than upgraded; the numbered files in `db/migrations/` upgrade an installed desktop copy instead ([Changing the schema](development.md#changing-the-schema)). After the schema changes, reset the database from `scripts/src` (with the virtual environment of step 4 active). Without `--yes` it only lists what it would delete. With `--yes` it drops every table, loads `db/schema.sql` and deletes the files in `backend/uploads/`. It only works on a database on this machine, and needs a role that owns the tables (`--database-url`, else `DATABASE_URL`). When the AI service's role exists (see [Database roles](#database-roles)), the reset grants it its privileges again:

```bash
python -m reset_db --yes
```

If your PostgreSQL credentials differ, adjust `DATABASE_URL` in the next steps (see [Configuration](#configuration)).

### 3. Pull the models

```bash
ollama pull qwen3.5:4b
ollama pull gemma4:e2b
ollama pull all-minilm
```

`all-minilm` (about 45 MB) is the router model: it places a document the packs' rules can't. Without it such a document waits for you to choose its domain.

Make sure Ollama is running before you start the AI service.

### 4. Install dependencies

```bash
# Backend
cd backend
go mod download
cd ..

# Frontend
cd frontend
npm install
cd ..

# AI service (pinned versions, in a virtual environment)
cd scripts
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd ..
```

### 5. Start the services

Each service runs in its own terminal.

Secrets aren't in the repository. Copy `backend/.env.example` to `backend/.env.local` and `scripts/.env.example` to `scripts/.env.local`, and put the same `INTERNAL_API_TOKEN` in both (at least 32 characters; `python -c "import secrets; print(secrets.token_hex(32))"` makes one). In `backend/.env.local`, set `DATABASE_URL` to the `intellidocs_api` role once it exists (see [Database roles](#database-roles)); until then, the `postgres` URL from step 2 works. Both `.env.local` files are gitignored.

**Windows (PowerShell).** Each directory has a `run.ps1` that reads its `.env.local` and starts the service:

```powershell
cd backend;  .\run.ps1     # Go API on http://localhost:8080
cd scripts;  .\run.ps1     # AI service on http://localhost:9000
cd frontend; .\run.ps1     # Web app on http://localhost:5173
```

**macOS / Linux:**

```bash
# Terminal 1: Go API on http://localhost:8080
cd backend
set -a; . ./.env.local; set +a   # DATABASE_URL, INTERNAL_API_TOKEN, ...
go run ./cmd/server
```

```bash
# Terminal 2: AI service on http://localhost:9000
cd scripts
source .venv/bin/activate
set -a; . ./.env.local; set +a   # INTERNAL_API_TOKEN (the backend's), INTELLIDOCS_ENV=dev
uvicorn insights_service:app --app-dir src --reload --host 127.0.0.1 --port 9000
```

```bash
# Terminal 3: web app on http://localhost:5173
cd frontend
npm run dev
```

### 6. Create the development accounts

There is no sign-up and there are no default passwords. For local development, `intellidocsctl seed-dev` creates an organisation ("Dev Hospital"), an admin (`dev-admin@intellidocs.test`), and a reviewer (`dev-reviewer@intellidocs.test`), both with the password you choose (at least 12 characters):

```bash
cd backend
export DATABASE_URL="postgres://postgres:postgres@localhost:5432/intellidocs?sslmode=disable"
export INTELLIDOCS_ENV=dev
export INTELLIDOCS_DEV_PASSWORD="choose a long dev password"
go run ./cmd/intellidocsctl seed-dev
```

On PowerShell, set the same variables with `$env:NAME = "value"`.

The API stops gracefully on Ctrl+C or SIGTERM: it takes no new requests and gives those in flight up to two minutes to finish. If it was killed between writing an upload's file and inserting its row, `go run ./cmd/intellidocsctl orphan-uploads` (with `DATABASE_URL`, and `UPLOADS_DIR` or `-dir`) lists the files in the uploads directory that no document names. It deletes nothing; check each and remove it by hand.

### 7. Try it out

1. Open http://localhost:5173 and log in as `dev-reviewer@intellidocs.test` with your `INTELLIDOCS_DEV_PASSWORD`.
2. **Folders** lists a folder for each person or vendor the app has filed documents for, and the folders you made yourself. You don't need one before uploading: the app files each document by the name printed on it.
3. Choose **Upload** at the top of any page and drop a lab report, prescription or invoice (PDF, JPG or PNG), optionally "for" a patient folder. Processing starts straight away: the app works out the document's kind (medical, finance or other) and files it into a folder by the name printed on it. **Documents** shows its status and updates itself; a domain the app wasn't sure of waits under **Needs you** to be confirmed or chosen. On a CPU each page takes a few minutes.
4. Open the document once it shows **Passed every check, not read by a person** or **Needs review** to read the values extracted from it; a document that needs review says which values to check and why, and waits for a reviewer to review them and sign it off. One that passed every check is done; read it against the upload before relying on it. **Processing details** and **Full trace** below show how it was produced.
5. Open a patient's or vendor's folder, choose its **Summary** tab and then **Build summary** to combine every processed document in it.
6. To load the synthetic datasets (the medical documents, then the invoices), run `python -m dataset.load --yes` from `scripts/src` (with `INTELLIDOCS_DEV_PASSWORD` set and the three services running; `--pack medical` or `--pack finance` for one); without `--yes` it only lists what it would upload. It uploads every file to the organisation into no folder, so the app files each one itself. Uploading starts model runs, live unless the AI service runs with offline replies (below).
7. On a folder (its **Ask** tab) or a document page (its **Ask** tab), ask a question, such as "What was the last haemoglobin?". The answer cites each value's page and lines, or says the records hold no answer ([How it works](how-it-works.md)).

## Configuration

| Variable | Used by | Default |
|---|---|---|
| `DATABASE_URL` | Backend (required), AI service (required unless `INTELLIDOCS_ENV=dev`) | none. With `INTELLIDOCS_ENV=dev` the AI service falls back to the local `intellidocs` database as `postgres`; otherwise it refuses to start. Point the AI service at the `intellidocs_ai` role (see [Database roles](#database-roles)) |
| `INTERNAL_API_TOKEN` | Backend and AI service (both required) | none; the same in both services, at least 32 characters, or neither starts |
| `HTTP_ADDRESS` | Backend | `:8080` (`backend/.env.example` uses `127.0.0.1:8080`) |
| `UPLOADS_DIR` | Backend | `./uploads` (resolved to an absolute path) |
| `INSIGHTS_SERVICE_URL` | Backend | `http://localhost:9000` |
| `REVIEW_APPLY_TIMEOUT` | Backend | `60s`; how long saving a review waits for the AI service (a Go duration, at most `10m`; the server's write timeout, 2 minutes, is lengthened when this needs it). The queue calls keep 10 s |
| `ALLOWED_ORIGINS` | Backend | `http://localhost:5173`; comma-separated browser origins that may call the API |
| `TRUSTED_PROXIES` | Backend | empty (`backend/.env.example` sets `127.0.0.1,::1`, the Vite proxy); comma-separated IP addresses of the proxies in front of the API. A request from one counts as coming from the last address in `X-Forwarded-For` that isn't a trusted proxy, for the login limit, sessions and the audit log; the header is ignored from anyone else. Without it, behind a proxy every user shares one login limit |
| `INTELLIDOCS_MODE` | Backend, AI service | unset; `desktop` in the desktop build, which the launcher starts. The API then signs its owner in by launch token and turns password login and links off, and needs `INTELLIDOCS_DESKTOP_OWNER` and `ALLOWED_HOSTS`. The AI service then refuses to start unless the two reading models are `qwen3.5:4b` and `gemma4:e2b` and the router model is `all-minilm`, all on Ollama on this machine, whatever the provider settings say |
| `INTELLIDOCS_DESKTOP_OWNER`, `INTELLIDOCS_DATA_DIR` | Backend (desktop mode) | none; the owner account's email, and the data folder `/environment` reports |
| `STATIC_DIR` | Backend | empty; the built frontend (`frontend/dist`, a folder holding `index.html`). When set, the API serves the app at `/` (with `index.html` for the app's own routes and the app's content security policy) and its own routes under `/api/`, as the Vite proxy does. The desktop build sets it |
| `ALLOWED_HOSTS` | Backend | empty (any); comma-separated `host:port` values a request's `Host` must be one of (case ignored), else 421. Keeps out a site that rebinds its own name to this machine. The desktop build names its loopback address and port |
| `COOKIE_SECURE` | Backend | `true`; set `false` only for a browser that won't keep a `Secure` cookie on plain-HTTP `localhost` |
| `INTELLIDOCS_APP_URL` | Backend, `intellidocsctl` | `http://localhost:5173`; where setup and reset links point |
| `INTELLIDOCS_ENV`, `INTELLIDOCS_DEV_PASSWORD` | `intellidocsctl seed-dev`, `dataset.load`, backend and AI service (`INTELLIDOCS_ENV` only) | none; `seed-dev` runs only with `INTELLIDOCS_ENV=dev`, and only then may the AI service and the eval runner fall back to the local database. The backend reports it on `GET /environment`, which the MCP server asks before it serves |
| `INTELLIDOCS_OFFLINE_REPLIES` | AI service (development only) | unset; `1` answers every model call offline, for walking the app with no model running: from the recorded replies (`scripts/evals/cassettes/`, the medical dataset) when one matches the request, else from the synthetic datasets' answer keys (a dataset page's transcription, a dataset document's type and printed values), else the call is refused and the document ends failed. Embedding calls are always refused, so routing falls to the rules or to a person. Refused at start unless `INTELLIDOCS_ENV=dev`, and never in desktop mode (`scripts/src/evals/offline.py`) |
| `INTELLIDOCS_EVAL_ADMIN_URL` | `evals.run` (required unless `INTELLIDOCS_ENV=dev`) | none; a connection to the server where the eval runner creates and drops its throwaway database. With `INTELLIDOCS_ENV=dev`, the local server as `postgres` |
| `INTELLIDOCS_EVAL_DB_NAME` | `evals.run` | `intellidocs_evals`; the throwaway database an eval run creates and drops. Give each run its own name to run two at once |
| `OLLAMA_HOST` | AI service, evals | `127.0.0.1:11434`; Ollama's own setting. Unless the deployment is declared synthetic, it must be this machine (localhost, a loopback address or `0.0.0.0`): the AI service refuses to start otherwise, and every model is treated as a cloud model (ADR 0005) |
| `INTELLIDOCS_PRIMARY_MODEL` | AI service | `qwen3.5:4b` |
| `INTELLIDOCS_CLOUD_MODELS` | AI service | none; comma-separated model names to treat as cloud models (case ignored). Only the two configured models are ever local |
| `INTELLIDOCS_FALLBACK_MODEL` | AI service | `gemma4:e2b` |
| `INTELLIDOCS_ROUTER_MODEL` | AI service | `all-minilm`; the embedding model the router asks when the packs' rules can't place a document. Always Ollama on this machine, in every deployment, a synthetic one too. Its floor and margin are measured for `all-minilm` only: another model's scores are kept as evidence but it never decides ([ADR 0019](adr/0019-intellidocs-routing-filing-and-folders.md)) |
| `INTELLIDOCS_PRIMARY_PROVIDER`, `INTELLIDOCS_FALLBACK_PROVIDER` | AI service, evals | `ollama`; where the role's model runs: `ollama`, `openai` (any OpenAI-compatible server; needs the base URL), or a hosted free tier: `nvidia`, `mistral`, `gemini`. See [Model providers](#model-providers) |
| `INTELLIDOCS_PRIMARY_BASE_URL`, `INTELLIDOCS_FALLBACK_BASE_URL` | AI service, evals | the provider's own (`OLLAMA_HOST` for `ollama`); the server the role's model is called at, such as `http://127.0.0.1:8000/v1` |
| `INTELLIDOCS_PRIMARY_RPM`, `INTELLIDOCS_FALLBACK_RPM` | AI service, evals | the provider's (`nvidia` 40, `mistral` 60, `gemini` 15, others none); the requests per minute calls are spaced to, `0` for none |
| `INTELLIDOCS_PRIMARY_EXTRA_BODY`, `INTELLIDOCS_FALLBACK_EXTRA_BODY` | AI service, evals | none; a JSON object added to every OpenAI-compatible request for the role, for a model's own settings |
| `NVIDIA_API_KEY`, `MISTRAL_API_KEY`, `GEMINI_API_KEY`, `INTELLIDOCS_OPENAI_API_KEY` | AI service, evals | none; the key of each provider in use (optional for `openai`). Keep keys in your shell or an untracked env file, never in the repository |
| `INTELLIDOCS_SYNTHETIC_DEPLOYMENT` | AI service | unset; `1`, with `INTELLIDOCS_ENV=dev`, declares every document the deployment holds synthetic, so the running service may use cloud models and a remote `OLLAMA_HOST`. Evals don't need it: they mark their own documents |
| `INTELLIDOCS_NUM_CTX` | AI service | `16384` (context window for each model call) |
| `INTELLIDOCS_WORKER` | AI service | `1`; `0` starts the service without its document worker (nothing queued is processed) |
| `INTELLIDOCS_REPAIR`, `INTELLIDOCS_REPAIR_TOOL_TURNS` | AI service | `fixed`, `3`; `tools` lets a repair read the document with read-only tools first, within that many model turns per repair (the fix's included) |
| `INTELLIDOCS_BREAKER_FAILURES`, `INTELLIDOCS_BREAKER_COOLDOWN_S` | AI service | `3`, `900`; consecutive model errors or timeouts that disable a model, and how long it stays disabled before it is tried again |
| `INTELLIDOCS_AUDIT_SAMPLE_RATE` | AI service | `0.10`; the share of `checks_passed` runs drawn as an optional audit sample, every value checked before it is finished (0 to 1); a record of pages only is marked ineligible ([API](api.md)) |
| `INTELLIDOCS_JOB_LEASE`, `INTELLIDOCS_JOB_HEARTBEAT_S`, `INTELLIDOCS_JOB_MAX_ATTEMPTS` | AI service | `5 minutes`, `60`, `3`; how long a claim lasts, how often it is renewed, and how many claims a job gets before it is set aside |
| `INTELLIDOCS_JOB_STOP_POLL_S` | AI service | `2`; how often a running job's worker reads whether a person asked to stop it |
| `INTELLIDOCS_LOG_FILE` | AI service logs (`observability`) | `scripts/logs/intellidocs.jsonl`; JSON log lines (ids, events, timings) without patient content, also on stderr. Set up when the service starts |
| `INTELLIDOCS_SPANS_FILE` | Backend and AI service | `logs/spans-api.jsonl` (the backend's working folder) and `spans-ai.jsonl` beside `INTELLIDOCS_LOG_FILE`; each process's spans as OTLP JSON lines (ids, names, statuses, token counts and timings, never content), rotated at 10 MB. Each process's metrics go to a file beside it (`metrics-api.jsonl`, `metrics-ai.jsonl`) every 60 seconds. `off` writes neither. The desktop app writes them to its logs folder |
| `INTELLIDOCS_OTLP_ENDPOINT` | Backend and AI service | unset; an OTLP/HTTP JSON collector on this machine (for example `http://127.0.0.1:4318/v1/traces`) that also receives the spans, and the metrics at `/v1/metrics` when the address ends in `/v1/traces`. An endpoint off this machine stops the process at start-up ([ADR 0006](adr/0006-durable-traceable-runs.md)) |
| `INTELLIDOCS_TRACE_RETENTION_DAYS` | Backend | `30`; how many days (1 to 3650) the spans stored for the **Traces** page are kept ([ADR 0006](adr/0006-durable-traceable-runs.md)) |
| `INTELLIDOCS_RESOURCE_DIR` | AI service | `scripts/` of the checkout, or the frozen build's own folder; where `prompt/` and `schemas/` are. A value that isn't a folder holding `prompt/` stops the service at start-up. The desktop launcher sets it |
| `INTELLIDOCS_CODE_VERSION` | AI service, backend (desktop mode) | the git commit of the checkout; the version recorded on each run where there is no git (the desktop build sets its release tag). In desktop mode the backend reports it on `GET /environment`, for the About page |
| `VITE_API_BASE_URL` | Frontend | `/api`, set in the committed `frontend/.env` (it holds no secret; a `frontend/.env.local` overrides it and stays untracked); the Vite dev server proxies it to the backend |
| `INTELLIDOCS_API_TARGET` | Frontend (Vite proxy) | `http://localhost:8080` |

The AI service reads its database settings and its token in one place, `scripts/src/settings.py`, and checks them when it starts: outside `INTELLIDOCS_ENV=dev`, a missing `DATABASE_URL` stops it at start-up instead of connecting somewhere by default, and a missing or short `INTERNAL_API_TOKEN` stops it everywhere. The Go server checks its own in `cmd/server/config.go`.

## Model providers

Each model runs on its role's provider ([ADR 0005](adr/0005-local-models-with-fallback.md)). Ollama on this machine is the default, so nothing below is needed for the usual setup. The same settings work for the AI service and the evals.

- **A local OpenAI-compatible server** (llama.cpp, vLLM, LM Studio): `INTELLIDOCS_PRIMARY_PROVIDER=openai` and `INTELLIDOCS_PRIMARY_BASE_URL=http://127.0.0.1:8000/v1`. On this machine it counts as local.
- **Ollama on another machine**, such as a GPU notebook: `INTELLIDOCS_PRIMARY_BASE_URL=http://<host>:11434` with the default `ollama` provider. It counts as cloud.
- **A hosted free tier**: `INTELLIDOCS_PRIMARY_PROVIDER=nvidia` (or `mistral`, `gemini`) and its key (`NVIDIA_API_KEY`, `MISTRAL_API_KEY`, `GEMINI_API_KEY`). Use accounts that hold no card, so a used-up quota is refused (HTTP 429) instead of billed.

`INTELLIDOCS_PRIMARY_MODEL` and `INTELLIDOCS_FALLBACK_MODEL` then name the model as that provider does. The fallback's settings are the same with `FALLBACK` in place of `PRIMARY`.

A cloud model gets only documents known to be synthetic. The evals mark their own. The running service sends its documents to one only with `INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1` and `INTELLIDOCS_ENV=dev`; without both, it refuses to start with a cloud model configured. Requests are spaced to the provider's rate, and a 429 is retried after its `Retry-After`. One that lasts counts as an outage, so an eval run stops and can be continued with `--resume`. A hosted model has no weight digest, so cassettes recorded from one can't detect that the provider changed the model behind its name.

## Database roles

The development setup connects as `postgres`, a superuser. Anywhere else, give the AI service its own role, `intellidocs_ai`, with only the privileges it uses ([`db/ai_service_role.sql`](../db/ai_service_role.sql)). It can read documents and write their transcription, read and write processing state (insights, jobs, records, pipeline runs and steps, model calls) and its checkpoints, file documents into folders and record each decision, read the folders' names and details the checks, the summaries and the chat need, read the chat's conversations, write its answers and record its model calls, and add its own trace spans and audit rows, plus read the uploader's name. It cannot read emails, password hashes, sessions or setup links, delete or truncate rows, or create, alter or drop tables in `public`. Create it once per database, as a superuser, after loading the schema, then give it a password:

```bash
psql -U postgres -d intellidocs -f db/ai_service_role.sql
psql -U postgres -d intellidocs -c "\password intellidocs_ai"
```

Then start the AI service with `DATABASE_URL="postgres://intellidocs_ai:<password>@localhost:5432/intellidocs?sslmode=disable"`. The script is safe to run again, and `python -m reset_db` runs it after a reset when the role exists, since dropping the tables drops their grants. `scripts/tests/test_ai_service_role.py` runs a document job and a folder summary as the role and checks what it is refused.

The Go API has its own role, `intellidocs_api` ([`db/api_role.sql`](../db/api_role.sql)), created and given a password the same way:

```bash
psql -U postgres -d intellidocs -f db/api_role.sql
psql -U postgres -d intellidocs -c "\password intellidocs_api"
```

It reads and writes accounts, sessions, links, folders and documents, adds and reads audit rows, writes, reads and expires trace spans, and reads the AI service's results. It can't delete a document or an account (deleting a document in the app is an update), change or delete an audit row, change an organisation, read the jobs, prompts or pipeline tables themselves (views give it the runs, steps, metrics and spans), or create, alter or drop a table. `reset_db` grants it again after a reset when it exists, and `backend/internal/db/role_test.go` runs every query the API makes as the role and checks what it is refused. The admin tools (`reset_db`, `intellidocsctl`) connect as the schema's owner.
