# API and MCP server

The Go API's routes, the AI service's internal routes, and the local MCP server that reads the records through the API.

## REST API


In desktop mode (`MEDSUM_MODE=desktop`, [ADR 0014](adr/0014-desktop-release.md)) there is no password: `POST /auth/login`, `/auth/setup`, `/auth/setup/info`, `/auth/password`, `POST /admin/users` and `POST /admin/users/{id}/reset-link` answer 404, and the launcher signs the owner in with a launch token instead.

The routes below are at the API's root. When the API also serves the built app (`STATIC_DIR`, as the desktop build does), they are under `/api/` instead (`/api/healthz`, `/api/auth/me`) and every other path is the app: a file of the build, or `index.html` for the app's own routes. When `ALLOWED_HOSTS` is set, a request with any other `Host` gets 421.

All backend routes except `/healthz`, `/auth/login`, `/auth/logout` and `/auth/setup*` need a session: the `medsum_session` cookie that `/auth/login` sets. Every request other than `GET` must also carry `X-Requested-With: med-sum`, and a browser request must come from an origin in `ALLOWED_ORIGINS` (CSRF protection).

| Method | Route | Description |
|---|---|---|
| `GET` | `/healthz` | Health check |
| `POST` | `/auth/login` | Log in with `{email, password}`; sets the session cookie and returns the account |
| `POST` | `/auth/logout` | End the session |
| `GET` | `/auth/me` | The logged-in account: id, email, name, roles, permissions, organisation |
| `GET` | `/auth/mode` | `{mode}`: `desktop` in the desktop build, else `standard`. Needs no session: the login page asks it to know whether to ask for a password |
| `POST` | `/auth/desktop-launch` | Desktop mode only (404 otherwise): `{token}`, a launch token from the launcher, swapped for a session of the owner account; returns the account. A token works once, within 60 s; 401 otherwise. Audited as a login with `method: desktop` |
| `POST` | `/internal/desktop/launch-token` | Desktop mode only (404 otherwise), for the launcher: needs `X-Internal-Token` (and the CSRF header); returns `{token, expires_in}` |
| `GET` | `/internal/desktop/document-events?since=` | Desktop mode only (404 otherwise), for the launcher's notifications: needs `X-Internal-Token`; returns `{events: [{document_id, status, at}], now}`, the owner's organisation's live documents whose processing ended (`checks_passed`, `needs_review`, `failed`) after `since` (RFC 3339), oldest first, at most 200. Without `since`, no events and only `now`. Ids and statuses only, so not audited ([ADR 0014](adr/0014-desktop-release.md)) |
| `GET` | `/environment` | `{environment, desktop}`: the API's `MEDSUM_ENV` (`dev`, or `unset`) and whether it is the desktop build, to a logged-in caller; in desktop mode also `version` and `data_folder`. The MCP server serves only when `environment` is `dev` |
| `GET` | `/models` | The two configured models from the AI service: `{ollama_reachable, models: [{role, name, installed, digest, evaluated_digest, evaluated_build}]}`; `evaluated_build` is null when either digest is unknown. Any logged-in caller (no patient data) |
| `POST` | `/auth/password` | Change the password with `{current_password, new_password}`; ends the account's other sessions. 409 when the password was changed meanwhile |
| `POST` | `/auth/setup/info` | `{token}` from a setup or reset link: whose account it is for |
| `POST` | `/auth/setup` | Set a password with `{token, password}` from a setup or reset link |
| `GET` | `/auth/sessions` | Your live sessions, with the current one marked |
| `DELETE` | `/auth/sessions` | End all your sessions except the current one |
| `DELETE` | `/auth/sessions/{id}` | End one of your sessions |
| `GET` | `/admin/users` | Staff of your organisation (admins) |
| `POST` | `/admin/users` | Invite `{email, full_name, registration_no?, roles}`; returns the account and its setup link (admins) |
| `PATCH` | `/admin/users/{id}` | Change `{roles?, status?, full_name?, registration_no?}`; `status` is `active` or `disabled` (admins) |
| `POST` | `/admin/users/{id}/reset-link` | A new setup link (invited account) or reset link (active account) (admins) |
| `GET` | `/admin/audit?actor=&patient=&from=&to=&before=` | Your organisation's audit log, newest first, 200 entries a page; `patient` also matches listings that showed the patient (`details.patient_ids`, e.g. the documents list) (`next_before` gives the next page); `from` and `to` are UTC dates, both inclusive, or RFC 3339 times, `to` exclusive (admins) |
| `GET` | `/admin/runs?before=` | Your organisation's pipeline runs, newest first, 200 a page (`next_before` gives the next page): graph version, start and end, end state, models, code version, step counts. No document, patient or content (admins) |
| `GET` | `/admin/runs/{id}` | One run and its steps: status, model and role, timings, tokens, prompt name, the checks that failed each (validator, severity, item and field, never the message) and a `replay_command` where it can be replayed (admins) |
| `GET` | `/patients?q=` | Your organisation's patients (up to 200), by part of the name or the start of the MRN; no `q` lists them all. Audited as `patients_listed`: a search keeps only that there was one and the count; the unsearched list also keeps the patients it showed in `details.patient_ids` ([ADR 0010](adr/0010-staff-access-and-security.md)) |
| `POST` | `/patients` | Add a patient `{full_name, mrn?, date_of_birth?, age_years?, sex?}` (`date_of_birth` as `YYYY-MM-DD`, or `age_years` when it isn't known, not both; `sex` is `F`, `M` or `O`). The MRN is optional (null or blank is none); 409 when it is taken by a patient not deleted, ignoring case and spaces. The response's `same_name_and_birth` counts the other patients with the same name and date of birth: a warning, not a refusal ([ADR 0015](adr/0015-patient-records-on-the-desktop.md)) |
| `GET` | `/patients/{id}` | One patient |
| `DELETE` | `/patients/{id}` | Delete a patient softly (permission `patient.delete`), with each of their documents still shown, in one transaction audited as `patient_deleted` with the count of documents. The patient then answers 404 everywhere, as another organisation's would, and leaves every list, search, page and tool answer; their summary is cleared and never rebuilt, and a document being processed stops without writing. The rows and files are kept. See [ADR 0015](adr/0015-patient-records-on-the-desktop.md) |
| `PATCH` | `/patients/{id}` | Change any of those fields; `null` clears an optional one. With `updated_at` as the page read it, 409 when the patient changed since (the edit form sends it); also 409 when another change lands while this one is saved |
| `GET` | `/patients/{id}/documents` | The patient's documents, newest first, each with its `insight_status`, uploader and `duplicate_of`; while one is processing, `progress` `{step, page?, pages?}` is the latest step of its running run (from the content-free `document_processing_steps` view), for the "Reading page 2 of 5" line |
| `POST` | `/patients/{id}/documents` | Upload a PDF, JPG or PNG (multipart field `file`, max 20 MB) and start processing it. One file per request: the app sends several picked or dropped files one after another. The same file uploaded again for the same patient is accepted and names the first as `duplicate_of`; the patient summary counts it once |
| `GET` | `/patients/{id}/summary` | The patient summary and its status (`none`, `processing`, `completed`, `failed`) |
| `POST` | `/patients/{id}/summary` | Start generating the patient summary |
| `POST` | `/patients/{id}/chat` | Ask a question about the patient's records, `{question, document_id?, conversation_id?}` (1-1000 characters): a new conversation, or the next question of the caller's own one. Stores it, hands its id to the AI service and answers 202 `{conversation_id, turn_id}`; 409 while the conversation has a question being answered. Needs `document.read`; 404 for another organisation's or a deleted patient, or a document of another patient. Not audited itself: the question's `chat_question` row comes with its outcome ([ADR 0017](adr/0017-questions-on-a-patients-records.md)) |
| `GET` | `/patients/{id}/chat` | The caller's own conversations about the patient, newest first: ids, dates, the document each was opened on and the number of questions; no question text, so not audited |
| `GET` | `/chat/{id}` | A conversation of the caller's with its questions and answers, each answer's citation chips (built by code, with the cited item's review state) and the chips corrected or deleted since; audited (`chat_conversation_read`). Writes the `chat_question` row of any question that ended unseen; returns nothing when a row can't be written |
| `GET` | `/chat/{id}/turns/{turn}` | Poll a question: `{status, progress}` while it is `queued` or `running`, then its outcome (`answered`, `abstained`, `refused`, `failed`, `unavailable`, `timed_out` or `cancelled`). The first time an outcome is returned, its `chat_question` audit row is written in the same transaction (ids, the documents read, the tools called and how often, the outcome and the time taken; never the question or the answer); if it can't be, the answer isn't returned. A question the AI service hasn't touched for 6 minutes is ended `timed_out` |
| `POST` | `/chat/{id}/turns/{turn}/cancel` | Stop a question: a queued one at once, a running one before its next model turn or tool call |
| `DELETE` | `/chat/{id}` | Hide a conversation (soft delete; a question under way is cancelled); audited (`chat_conversation_deleted`). Deleting the patient hides all of theirs |
| `GET` | `/patients/{id}/summary/print` | The stored summary in its print layout, `{html}`: a header with the app's version, the time printed and each listed document's state now, in words. 404 when there is no summary; 503 when the AI service can't build it; audited (`summary_printed`) ([ADR 0015](adr/0015-patient-records-on-the-desktop.md)) |
| `GET` | `/patients/{id}/export` | The patient's records as one zip (`med-sum-export-<date>.zip`): `README.txt`, `patient.json`, `summary.html` (the summary's print layout, when there is one), `documents.json` (each live document's folder, name, upload time and state) and `documents/NN/` with `original.<ext>`, and, for a document with a record, `page.html` (its print layout) and `record.json` (the record as reviewed). Deleted documents are left out. Everything is gathered before the first byte: 503 when the AI service can't build a page, with nothing sent and no audit row. Audited (`patient_exported`, with counts only). Permission `document.read` ([ADR 0015](adr/0015-patient-records-on-the-desktop.md)) |
| `GET` | `/documents/{id}` | One document: name, patient, uploader, status |
| `DELETE` | `/documents/{id}` | Delete a document (any clinician of the organisation, permission `document.delete`). It disappears from the patient's record, and the summary page is cleared at once and rebuilt; its rows and file are kept |
| `GET` | `/documents/{id}/insight` | Get the summary and its status (`not_started`, `processing`, `checks_passed`, `verified`, `needs_review`, `failed`). `checks_passed`: every value passed its checks, done but read by no person; no run ends `verified`, and a sign-off is optional |
| `POST` | `/documents/{id}/insight` | Start or retry processing |
| `GET` | `/documents/{id}/print` | The document's page in its print layout, `{html}`, built by the AI service from the record as reviewed: every value with its page and lines (`p2:3-4`), and a header with the app's version, the time printed and the document's state in words. 404 before the document has a record; 503 when the AI service can't build it; audited (`document_printed`) ([ADR 0015](adr/0015-patient-records-on-the-desktop.md)) |
| `GET` | `/documents/{id}/record` | The document's structured record as stored: every printed and derived value, the page transcriptions, and each item's provenance. `citations` lists every value's page, lines and quoted text with its item's review status (`validated`, `low_confidence`, ...) and the reasons it was flagged. With `?view=reviewed` it also returns `reviewed`, the record with every clinician's correction applied and each corrected item's derived values computed again (by the AI service; a record without corrections is its own view), which the document page shows; 503 when that can't be computed, with nothing sent and no audit row. `audit` is the document's open audit sample of this record's run, or null: `sampled_at` and `unreviewed`, the ids (`document`, `patient` or an item's id) not yet confirmed or corrected during it, which the document page opens in audit mode from and marks value by value. 404 before the document has a record |
| `POST` | `/documents/{id}/reprocess` | Process the document again from the start, as a new run |
| `GET` | `/documents/{id}/file` | The original upload, for checking values against it (PDF, JPEG or PNG, by the type the upload checked). The one response the app may frame (its CSP names the app's origins in `frame-ancestors`); its CSP also sets `sandbox`, so a PDF's own JavaScript runs nowhere. Viewing it is audited |
| `GET` | `/documents/{id}/processing` | How the document's latest pipeline run went, step by step: status, model and its role, duration, attempt, model calls and the checks that failed each step (validator, severity, item and field, never the message or any value); viewing it is audited |
| `GET` | `/documents/{id}/trace?run=` | The document's full trace: its runs, newest first, and one run in full (the latest, or the `run` given): each step's input, output, findings with their messages, error, tokens and prompt, the prompt texts by hash, and a `replay_command` for each step that can be replayed. 404 for a run of another document; viewing it is audited |
| `POST` | `/documents/{id}/trace/replay` | Replay one of the document's steps `{step_id}` (clinicians): 404 for a step of another document, 409 for one that can't be replayed; audited (`step_replay_requested`). The AI service runs it in the worker's turn, one at a time and never beside a document, and writes nothing. 202 with its state: `queued` (with `ahead` and `waiting_for_document`), `running`, `done` or `failed` (with `error`) ([ADR 0006](adr/0006-durable-traceable-runs.md)) |
| `GET` | `/documents/{id}/trace/replay?step=` | The replay's state; once `done`, its `result` (`node`, `page`, `stored_model`, `models`, `prompt_name`, `prompt_current`, `same`, `diff`), whose every read is audited (`step_replay_viewed`). 404 when none was asked for; results are kept in the AI service's memory, the last 20 for an hour |
| `POST` | `/documents/{id}/review` | A clinician's review of one value: `{action: "confirm", item_id}` or `{action: "correct", item_id, field, value, note?}`, with the `record_updated_at` the page loaded (409 when the record changed since, or while the document is processed). The model's reading is kept beside every correction. A corrected value that fails a value check (units, flag against range, dates) answers 422 with its `findings` and is saved when sent again with `accept_findings: true`. A review of the document while it awaits review with LC-13 (printed for another patient) or LC-17 (a results row may be missing) must list each in `acknowledge: ["LC-13", ...]`, else 422; the acknowledged ids go in the audit row's details. When nothing awaits review the patient summary is rebuilt; a `needs_review` document stays so until it is signed off |
| `GET` | `/documents?patient=&status=&attention=1` or `?audit=1` | Every document of your organisation, newest first, across patients (500 at most), each with its patient, its type and `document_date` (the date as read, or the date a review left once a clinician corrected or added one; a document reviewed before 2026-12-05 shows the date as read until its next review), `status` (`not_started` before any run), `status_since`, how many values are `flagged`, and `audit_open`. `patient` and `status` filter; `attention=1` keeps what needs attention (`needs_review` and `failed`; a `checks_passed` document needs no sign-off and is never in it); `audit=1` keeps instead the open audit samples, which are optional work (400 for both, or an unknown status). Permission `document.read`; audited as `documents_listed` with the patients it showed in `details.patient_ids`. See [ADR 0015](adr/0015-patient-records-on-the-desktop.md) and [ADR 0011](adr/0011-clinician-review.md) |
| `POST` | `/documents/{id}/sign-off` | Sign off as verified a `needs_review` document whose flagged values have all been reviewed (required; 409 before that), or a `checks_passed` one (optional): `{record_updated_at}`, the record the clinician read, as in a review (permission `review.write`, audited as `document_signed_off`); 409 when the record changed since, when the document can't be signed off (verified already, or being processed), or is an open audit sample (finish its audit instead). See [ADR 0013](adr/0013-model-choice-after-the-first-live-evals.md) |
| `POST` | `/documents/{id}/audit-complete` | Finish the audit of a `checks_passed` document sampled for one, once every value (the document's details, the patient's and each item) has been confirmed or corrected during the audit (409 until then, and when it is not waiting for an audit); it leaves the queue, verified, and its patient summary is rebuilt. Corrections made during the audit count as errors the pipeline let through |

Patient, document and summary routes need the clinician role and `/admin/*` the admin role; without it the answer is 403. Patients, documents and accounts in another organisation are answered with 404.

The AI service exposes `GET /health` (with each model's circuit-breaker state) and internal routes: `POST /internal/generate-insights` and `POST /internal/reprocess-document` queue a document (404 when it, or its patient, is deleted, which the API passes on as 404), `POST /internal/generate-patient-summary` starts a patient's summary, `POST /internal/chat` answers a stored question in the background (`{turn_id}`; the question, its patient and conversation are read from the database), and `POST /internal/review-apply` applies a clinician's review to a record the API sends it (it reads and writes nothing; the API stores the result with its audit row), `POST /internal/reviewed-view` returns a record the API sends it with its corrections applied (also a pure function), and `POST /internal/print-view/document` and `POST /internal/print-view/summary` build the print layouts from a record or a stored summary the API sends (pure functions too). `GET /internal/models` lists the two configured models with the digest Ollama has for each and the one the evals measured (from `evaluated-models.json` beside the prompts, which the desktop build ships). All of them require an `X-Internal-Token` header.
| `POST` | `/internal/replay` | Queue a replay `{step_id}` for the trace screen (503 when the process runs no worker) |
| `GET` | `/internal/replay/{step_id}` | A replay's state and, once done, its comparison; 404 when none |

The desktop launcher (`medsum.exe`, [Windows desktop app](desktop.md)) serves its own status page on another loopback port, which answers even when the API never started. It is not an API: `GET /start/<key>` sets a cookie with that run's random key and redirects to `/`, the page. `GET /status.json` gives the phase, each part's state, the fix for a failure, the missing models and the downloads' progress. `POST /pull` (`{model}`, one of the two desktop models), `POST /check` (Ollama and the models again), `POST /open` (a launch URL for the app) and `POST /quit` (stop Med-Sum, as the tray does) each need the cookie and `X-Requested-With: med-sum`. Any other `Host` than the page's own address gets 421.

A Postman collection is in [`postman/collections/`](../postman/collections/med-sum.postman_collection.json). It uses the variables `backend_url`, `ai_service_url`, `email`, `password` and `internal_api_token` (your `.env.local` value; the collection holds none). Log in first: Postman keeps the `medsum_session` cookie from that response and sends it with every later request, and each request that changes something carries `X-Requested-With: med-sum`.

## MCP server

A local [MCP](https://modelcontextprotocol.io) server lets an MCP client (a desktop assistant, an IDE, an agent) read the records with the same read-only tools the repair step uses. It never connects to the database: it reads through the API, logged in as its own clinician account, so the account's organisation, its permissions and the audit log apply to every call. See [ADR 0012](adr/0012-shared-tool-layer.md).

> **Synthetic data only.** Whatever a tool returns goes to the client's model, and many clients run their model at a cloud provider. Real patient data must never be served to one. The server starts only with `MEDSUM_ENV=dev`, where every document is synthetic (the [synthetic dataset](development.md#synthetic-dataset), loaded with `python -m dataset.load --yes`). It also asks the API (`GET /environment`) and serves only when the API itself runs with `MEDSUM_ENV=dev`.

| Tool | Reads | Answers with |
|---|---|---|
| `find_patients` | `GET /patients?q=` | patients of the organisation by part of the name or the start of the MRN (at most 25) |
| `list_documents` | `GET /patients/{id}/documents` | a patient's documents, newest first, with their processing status |
| `list_items` | `GET /documents/{id}/record` | the record's items (lab results, medicines, conditions, ...), each with its id, review status and citation |
| `get_item` | `GET /documents/{id}/record` | one item as parsed, as clinicians reviewed it, with what code derived, the text of the lines it cites, and its review: status, why the checks flagged it, and the latest correction (field, what was read, the new value, who and when), since a corrected value differs from the lines it cites |
| `search_transcription` | `GET /documents/{id}/record` | the transcription's lines that contain some text (at most 12) |
| `get_lines` | `GET /documents/{id}/record` | lines of one page of the transcription (at most 40) |
| `get_text_layer` | `GET /documents/{id}/record` | the PDF's own text of one page, which the transcription is checked against |
| `find_values` | `GET /patients/{id}/documents`, then `GET /documents/{id}/record` for each finished one | one test's (or vital's) values across the patient's finished documents (`checks_passed`, `needs_review`, `verified`), oldest first: each value as printed, its unit, ranges, flag, review status, the cited lines, and the document's type and date (at most 40). The test is matched by code: by analyte when the unit table knows the name, else by the printed name. The in-app chat offers the same tool |

Every answer is `{"citations": [...], "result": {...}}`, and every entry of the result carries its own `cite`: `patient:<id>`, `document:<id>`, `document:<id>#p2:7-9` (transcription lines) or `document:<id>#text-layer:p3:1-40`. No value comes without the place it was read from. Each tool call is one API request, so one audit row (`find_values`: one for the list and one per document it reads), and the row's details name the tool (the server sends `X-Medsum-Tool`). Admins see the rows on the Audit log page, under the server's account. A call whose arguments don't fit the tool's schema is answered before any request is made and reads nothing. When the API can't be reached or its answer can't be read, the answer is the error `unavailable`, and the server logs the error's type only.

**Set it up.** Create an account for the server alone, so its reads are told apart from a person's, and set its password with the link `medsumctl` prints:

```bash
cd backend
go run ./cmd/medsumctl create-user --email mcp-client@med-sum.test --name "MCP client"
```

Then copy `scripts/mcp.env.example` to `scripts/mcp.env.local` (untracked) and fill in `MEDSUM_MCP_EMAIL` and `MEDSUM_MCP_PASSWORD`. `MEDSUM_MCP_API_URL` defaults to `http://localhost:8080`; it must be `https`, or `http` to this machine (`localhost`, `127.0.0.1`), since the server sends its password there. `MEDSUM_ENV=dev` must stay. A variable set in the environment wins over the file. When the session ends (idle or absolute timeout, a revoke, a new password), the server logs in again.

**Connect a client.** The server speaks MCP over stdio: the client starts it as a subprocess. Most clients take a JSON entry like this one, with your clone's paths (on macOS or Linux, the interpreter is `scripts/.venv/bin/python`):

```json
{
  "mcpServers": {
    "medsum": {
      "command": "D:/path/to/med-sum/scripts/.venv/Scripts/python.exe",
      "args": ["-m", "medsum_mcp"],
      "env": { "PYTHONPATH": "D:/path/to/med-sum/scripts/src" }
    }
  }
}
```

The API must be running. To try the server by hand, run `python -m medsum_mcp` from `scripts/src`, or point the MCP Inspector at that command. The server's log lines go to stderr and hold the tool, the outcome, the status and the time, never an argument or a value.

**Measure a client.** `python -m evals.mcp_eval --live` asks a local model questions about the synthetic patients, answered through the server, and scores each answer (see [Evals](development.md#evals)). It has not been run yet.

