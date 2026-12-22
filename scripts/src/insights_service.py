#!/usr/bin/env python

"""
Insights Generation Service (FastAPI)

- Exposes:
    GET  /health
    GET  /internal/models                   (which model builds Ollama has)
    GET  /internal/metrics/live             (this process's state, for the metrics page)
    POST /internal/generate-insights        (queue a document's job)
    POST /internal/reprocess-document       (queue it again, as a new run)
    POST /internal/stop-document            (stop its queued or running job)
    POST /internal/replay                   (queue a step's replay)
    GET  /internal/replay/{step_id}         (its state and comparison)
    POST /internal/chat                     (answer a stored question)
    POST /internal/generate-summary         (background, per entity folder)
    POST /internal/print-view/document      (a document's page, in print layout)
    POST /internal/print-view/summary       (a folder's summary, in print layout)
    POST /internal/reviewed-view            (a record with its corrections applied)
    POST /internal/review-apply             (a person's review of a record)
    POST /internal/resolve                  (a person's decision clears a signal)
    POST /internal/recheck                  (re-check a document's checks across documents)
    POST /internal/match-key                (a name's filing key, for a folder)
    POST /internal/org-view                 (a pack's view over an organisation)

- Folder summaries: built on request, and rebuilt by the worker after a
  document job ends when its folder already has one and has no other
  document queued or running (refresh_after_document), so a batch of
  uploads rebuilds it once, at the end.

- Internal only: /internal/* requires the X-Internal-Token header to match
  INTERNAL_API_TOKEN. No CORS, so browsers cannot call it; the Go backend
  checks the caller's organisation and forwards requests here.

- Documents: a request queues a job (document_jobs, the jobs table), and a
  worker thread started with the app takes jobs one at a time and runs each
  document through the pipeline graph (pipeline.graph): transcribe,
  classify, parse with repair and the fallback model, validate, render.
  The document ends checks_passed or needs_review, or failed with its
  error; only a reviewer's sign-off makes it verified.
  INTELLIDOCS_WORKER=0 starts the app without the worker (tests).

- Logs: structured JSON lines on stderr and in config.LOG_FILE, set up when
  the app starts (observability.configure_logging). They carry ids, events
  and sizes, never document content or exception messages.
"""

import dataclasses
import hmac
import json
import threading
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, BackgroundTasks, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
import psycopg

import os

import config
import document_jobs
import domains
import llm
import model_health
import replays
import settings
from document_jobs import LostClaim
from observability import configure_logging
from observability import export, metrics, tracecontext
from observability.context import ModelCall, model_call_sink
from observability.redact import redact
from pipeline import checkpoints
from pydantic import ValidationError
from record.review import ReviewError, ReviewRequest


# -------------------------------------------------------------------
# Logging
# -------------------------------------------------------------------
logger = logging.getLogger("intellidocs.service")


def _obs(event: str, **fields) -> dict:
    """`extra` for a log line: an event name and ids or counts, never content."""
    return {"obs": {"event": event, **fields}}


# -------------------------------------------------------------------
# FastAPI app + internal auth
# -------------------------------------------------------------------
# Shared with the Go backend (same variable name there).
# Set from settings when the app starts, which refuses to start without a
# strong one; tests that skip the start-up set it themselves.
INTERNAL_API_TOKEN = ""


def worker_enabled() -> bool:
    return os.environ.get("INTELLIDOCS_WORKER", "1") != "0"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fails here, at start-up, when DATABASE_URL is missing outside
    # INTELLIDOCS_ENV=dev or INTERNAL_API_TOKEN is missing or short, instead of
    # at the first job or call.
    global INTERNAL_API_TOKEN
    INTERNAL_API_TOKEN = settings.load().internal_api_token
    # Nor does it start with OLLAMA_HOST or a configured model off this
    # machine, unless INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1 declares every document
    # synthetic (docs/adr/0005-local-models-with-fallback.md).
    llm.require_local_host()
    # In desktop mode, only the two evaluated models and the router model,
    # on local Ollama, even if the environment names another provider
    # (docs/adr/0014-desktop-release.md).
    llm.require_desktop_local()
    configure_logging(log_file=config.LOG_FILE)
    # Spans go beside the log file, and to a collector only on this machine:
    # another endpoint stops the service here (observability/export.py).
    spans = export.configure(log_file=config.LOG_FILE, connect=get_db_connection)
    reporter = metrics.Reporter(spans, document_jobs.connect, export.SERVICE_NAME)
    reporter.start()
    logger.info("service started", extra=_obs("service_started"))
    worker = None
    queue = None
    if worker_enabled():
        checkpoints.setup()  # the checkpoint tables, created or migrated
        queue = replays.Replays()
        worker = document_jobs.Worker(
            after_job=refresh_after_document,
            idle=refresh_stale_summary,
            replays=queue,
        )
        queue.wake = worker.wake.set
        worker.start()
    app.state.worker = worker
    app.state.replays = queue
    try:
        yield
    finally:
        if worker is not None:
            worker.stop(timeout=5)
        reporter.stop()
        spans.close()
        export.set_exporter(None)


# No /docs, /redoc or /openapi.json: the service is internal, and its
# routes are documented in docs/api.md.
app = FastAPI(
    title="Insights Generation Service",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


def require_internal_token(x_internal_token: str = Header(default="")) -> None:
    """Endpoints act on any document or folder ID, so only the backend may call them."""
    if not INTERNAL_API_TOKEN:
        raise HTTPException(
            status_code=503, detail="INTERNAL_API_TOKEN is not configured"
        )
    if not hmac.compare_digest(x_internal_token.encode(), INTERNAL_API_TOKEN.encode()):
        raise HTTPException(status_code=401, detail="invalid internal token")


# A folder summary job 'processing' this long without a heartbeat is
# treated as abandoned and may be claimed again.
STALE_PROCESSING_AFTER = "30 minutes"

# How often a summary run renews its claim, so a build that takes longer
# than STALE_PROCESSING_AFTER (the overview on a slow CPU) is not taken over
# while it is alive. Same rule as document jobs.
# See docs/adr/0006-durable-traceable-runs.md.
SUMMARY_HEARTBEAT_S = document_jobs.HEARTBEAT_S


# -------------------------------------------------------------------
# Models
# -------------------------------------------------------------------
class GenerateInsightsRequest(BaseModel):
    document_id: str


# How many documents one stop request may name, as the API's bulk actions.
MAX_STOP_DOCUMENTS = 200


class StopDocumentsRequest(BaseModel):
    """One document (`document_id`) or several (`document_ids`), not both."""

    document_id: str | None = None
    document_ids: list[str] | None = Field(
        default=None, min_length=1, max_length=MAX_STOP_DOCUMENTS
    )

    def ids(self) -> list[str]:
        if (self.document_id is None) == (self.document_ids is None):
            raise HTTPException(
                status_code=422, detail="give document_id or document_ids"
            )
        ids = [self.document_id] if self.document_id is not None else self.document_ids
        return list(dict.fromkeys(ids))


class RecheckRequest(BaseModel):
    document_id: str
    reason: str = Field(pattern=r"^(corrected|filed|deleted|details)$")


class ReplayRequest(BaseModel):
    step_id: str


class GenerateSummaryRequest(BaseModel):
    domain: str = Field(min_length=1, max_length=40)
    owner_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class ChatRequest(BaseModel):
    turn_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class ReviewApplyRequest(BaseModel):
    record: dict
    review: ReviewRequest


class ResolveRequest(BaseModel):
    record: dict
    signal_id: str = Field(pattern=r"^[A-Z]+-I?\d+$")
    # The id of the person's decision that resolves it (the decision trail).
    decision_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class MatchKeyRequest(BaseModel):
    domain: str = Field(pattern=r"^[a-z_]+$")
    name: str = Field(min_length=1, max_length=200)


class OrgViewRequest(BaseModel):
    domain: str = Field(pattern=r"^[a-z_]+$")
    view: str = Field(pattern=r"^[a-z_]+$")
    org_id: uuid.UUID
    params: dict[str, str] = {}


class ReviewedViewRequest(BaseModel):
    record: dict


class DocumentPrintRequest(BaseModel):
    record: dict
    status: str
    version: str
    printed_at: datetime


class SummaryPrintRequest(BaseModel):
    html: str
    # The pack whose summary page this is; every call names it.
    domain: str
    statuses: dict[str, str]
    version: str
    printed_at: datetime


# -------------------------------------------------------------------
# Review
# -------------------------------------------------------------------
@app.post("/internal/review-apply", dependencies=[Depends(require_internal_token)])
def review_apply_endpoint(req: ReviewApplyRequest):
    """
    Apply one person's review (a confirmation, or a correction of one
    field) to a document's record and return the new record, the checks
    on a corrected value, the item's signal ids, the model's reading of
    the corrected field, how many values still await review, and the
    document page built again from the reviewed record. The record's own
    pack applies it (docs/adr/0018-domain-packs.md).

    It reads and writes nothing: the Go backend loaded the record (having
    checked the organisation and the permission) and stores the result with
    its audit row in one transaction. See docs/adr/0011-clinician-review.md.
    Nothing here is logged but ids: the record and the values are case
    or case data.
    """
    try:
        pack = domains.of_record(req.record)
        outcome = pack.apply_review(req.record, req.review)
    except ReviewError as exc:
        # The message names ids and fields only (ReviewError's promise).
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except (ValidationError, KeyError):
        raise HTTPException(
            status_code=422, detail="the record or the review is not valid"
        ) from None
    logger.info(
        "review applied",
        extra=_obs(
            "review_applied",
            document_id=outcome.record["document"]["document_id"],
            domain=pack.name,
            item_id=req.review.item_id,
            action=req.review.action.value,
            findings=len(outcome.findings),
            flagged=outcome.flagged,
        ),
    )
    return dataclasses.asdict(outcome)


@app.post("/internal/resolve", dependencies=[Depends(require_internal_token)])
def resolve_endpoint(req: ResolveRequest):
    """
    A person's decision resolves one signal of a document's record (LC-30
    when they confirm the domain the embedding model chose): its reasons
    come off every value that carries them, and the record's end state is
    read again by the rule a run's finish uses (pipeline/end_state.py).
    Returns the record, its end state and the page built again from it.

    It reads and writes nothing, like review-apply: the Go backend loaded
    the record and stores the result, the person's decision and its audit
    row in one transaction. A signal the record doesn't carry is refused.
    See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    from pipeline import end_state as ends

    try:
        pack = domains.of_record(req.record)
        record = pack.stored_record(req.record)
        cleared = ends.resolve(record, req.signal_id)
    except (ValidationError, KeyError):
        raise HTTPException(status_code=422, detail="the record is not valid") from None
    except ValueError:
        raise HTTPException(
            status_code=422, detail=f"the record carries no {req.signal_id}"
        ) from None
    state = ends.end_state(record)
    data = record.model_dump(mode="json")
    html = pack.reviewed_page(pack.load_record(data))
    logger.info(
        "signal resolved",
        extra=_obs(
            "signal_resolved",
            document_id=record.document.document_id,
            domain=pack.name,
            signal=req.signal_id,
            decision_id=req.decision_id,
            values=cleared,
            end_state=state,
        ),
    )
    return {"record": data, "end_state": state, "html": html}


@app.post("/internal/match-key", dependencies=[Depends(require_internal_token)])
def match_key_endpoint(req: MatchKeyRequest):
    """
    The key a name files documents by in a domain, by the pack's own rule
    (the one filing uses), for a name a person gives an entity folder.
    It reads and writes nothing. {"key": null} when the name can't file a
    document (a suffix alone, say); an unknown domain, or one that files
    nothing, is refused. See
    docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    try:
        filing = domains.get(req.domain).filing
    except KeyError:
        raise HTTPException(status_code=422, detail="unknown domain") from None
    if filing is None:
        raise HTTPException(status_code=422, detail="the domain files nothing")
    return {"key": filing.match_key(req.name)}


@app.post("/internal/org-view", dependencies=[Depends(require_internal_token)])
def org_view_endpoint(req: OrgViewRequest):
    """
    One of a pack's views over the whole organisation's documents (a
    total of its spend, say), built by code with no model from what the
    database holds, scoped to the organisation in its SQL. It writes
    nothing; the API audits the read. An unknown domain or view, or
    parameters the view refuses, answer 422.
    """
    try:
        view = domains.get(req.domain).org_views[req.view]
    except KeyError:
        raise HTTPException(status_code=422, detail="unknown view") from None
    conn = get_db_connection()
    try:
        answer = view(conn, str(req.org_id), req.params)
    except ValueError:
        raise HTTPException(status_code=422, detail="invalid parameters") from None
    finally:
        conn.close()
    logger.info(
        "organisation view built",
        extra=_obs("org_view", pack=req.domain, rows=len(answer.get("rows", []))),
    )
    return answer


@app.post(
    "/internal/print-view/document", dependencies=[Depends(require_internal_token)]
)
def document_print_endpoint(req: DocumentPrintRequest):
    """
    A document's page in its print layout, from its stored record as
    reviewers left it: every value with its page and lines, and a
    header with the version, the time printed and the document's state.
    Reads, writes and logs nothing, like reviewed-view. See
    docs/adr/0015-patient-records-on-the-desktop.md.
    """
    # The record's own pack loads it and lays out its page
    # (docs/adr/0018-domain-packs.md).
    try:
        pack = domains.of_record(req.record)
        view = pack.load_record(req.record)
    except (ValidationError, KeyError):
        raise HTTPException(status_code=422, detail="the record is not valid") from None
    html = pack.print_page(
        view, status=req.status, version=req.version, printed_at=req.printed_at
    )
    return {"html": html}


@app.post(
    "/internal/print-view/summary", dependencies=[Depends(require_internal_token)]
)
def summary_print_endpoint(req: SummaryPrintRequest):
    """
    A stored summary (an entity folder's, of the pack `domain`) in its
    print layout: its header gains the version, the time printed and each
    listed document's state now. Reads, writes and logs nothing.
    """
    try:
        pack = domains.get(req.domain)
    except KeyError:
        raise HTTPException(status_code=422, detail="unknown domain") from None
    try:
        html = pack.summary.print_page(
            req.html,
            statuses=req.statuses,
            version=req.version,
            printed_at=req.printed_at,
        )
    except ValueError:
        raise HTTPException(status_code=422, detail="not a summary page") from None
    return {"html": html}


@app.post("/internal/reviewed-view", dependencies=[Depends(require_internal_token)])
def reviewed_view_endpoint(req: ReviewedViewRequest):
    """
    A stored record as reviewers left it: every correction applied and
    the derived values of each corrected item computed again, by the same
    code that built them. The document page's list of values shows this
    view, as its code-built page does (see docs/adr/0011-clinician-review.md).

    Like review-apply it reads and writes nothing: the Go backend sends the
    record it loaded after its own checks. Nothing is logged; the record is
    case data.
    """
    try:
        view = domains.load_record(req.record)
    except (ValidationError, KeyError):
        raise HTTPException(status_code=422, detail="the record is not valid") from None
    return {"record": view.model_dump(mode="json")}


# -------------------------------------------------------------------
# Real worker — calls your VLM + SLM pipeline
# -------------------------------------------------------------------


def incoming_trace(traceparent: str = Header(default="")) -> str | None:
    """
    The request's W3C traceparent (observability/tracecontext.py), checked;
    None when it is missing or malformed, and the work starts a new trace.
    Passed on explicitly: the work it starts runs on other threads.
    """
    parent = tracecontext.parse(traceparent)
    return parent.header() if parent else None


def get_db_connection():
    """Postgres at DATABASE_URL (settings.database_url)."""
    return psycopg.connect(settings.database_url())


def request_document(
    document_id: str, *, reprocess: bool = False, traceparent: str | None = None
) -> str:
    """Queue the document's job and wake the worker; see document_jobs.enqueue."""
    with document_jobs.connect() as conn:
        result = document_jobs.enqueue(
            conn, document_id, reprocess=reprocess, traceparent=traceparent
        )
    worker = getattr(app.state, "worker", None)
    if worker is not None:
        worker.wake.set()
    return result


# -------------------------------------------------------------------


@app.get("/health")
async def health():
    """
    The service is up, and each model's circuit breaker (model_health):
    closed, open (skipped until its cool-down ends) or half-open (being
    probed). A model appears once it has been called.
    """
    return {"status": "ok", "model_health": model_health.snapshot()}


@app.get("/internal/metrics/live", dependencies=[Depends(require_internal_token)])
def live_metrics_endpoint(request: Request):
    """
    This process's state now, for the API's metrics page: each model's
    circuit breaker, what the job worker is doing and the span exporter's
    queue (observability/metrics.py).
    See docs/adr/0006-durable-traceable-runs.md.
    """
    worker = getattr(request.app.state, "worker", None)
    return metrics.live(worker, export.exporter())


EVALUATED_MODELS_FILE = "evaluated-models.json"


def evaluated_digests() -> dict[str, str]:
    """
    The digests the evals measured each model at, from the release's
    evaluated-models.json beside the prompts ({"models": {name: digest}}),
    or none when the file is missing (a checkout) or unreadable.
    """
    path = os.path.join(config.RESOURCE_DIR, EVALUATED_MODELS_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f).get("models", {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(k).lower(): str(v) for k, v in found.items() if isinstance(v, str)}


@app.get("/internal/models", dependencies=[Depends(require_internal_token)])
def models_endpoint():
    """
    The configured models (the primary, the fallback and the router's):
    whether Ollama has each, the digest it has and the digest the evals
    measured (none yet for the router's, shown as not known). A differing
    digest is shown as "not the evaluated build", never blocked
    (docs/adr/0014-desktop-release.md).
    """
    installed = llm.installed_models()
    evaluated = evaluated_digests()
    models = []
    for role, name in (("primary", config.PRIMARY_MODEL),
                       ("fallback", config.FALLBACK_MODEL),
                       ("router", config.ROUTER_MODEL)):  # fmt: skip
        digest = None
        if installed is not None:
            digest = installed.get(name) or installed.get(f"{name}:latest")
        expected = evaluated.get(name.lower())
        models.append({
            "role": role,
            "name": name,
            "installed": bool(digest),
            "digest": digest or None,
            "evaluated_digest": expected,
            "evaluated_build": None if not (digest and expected)
            else digest == expected,
        })  # fmt: skip
    return {"ollama_reachable": installed is not None, "models": models}


@app.post("/internal/generate-insights", dependencies=[Depends(require_internal_token)])
def generate_insights_endpoint(
    req: GenerateInsightsRequest, traceparent: str | None = Depends(incoming_trace)
):
    """
    Queue processing for a document. Called by the Go backend after it has
    checked access to the document. A document that already reached an
    end state, or has a job open, is left as it is; `result` says which.
    Plain `def`: the database call blocks, so FastAPI runs it in a thread.
    """
    logger.info(
        "document job requested",
        extra=_obs("job_requested", document_id=req.document_id),
    )
    result = request_document(req.document_id, traceparent=traceparent)
    if result == "no_such_document":
        # Gone (or deleted) since the API checked it: nothing is queued.
        raise HTTPException(status_code=404, detail="no such document")
    return {"status": "accepted", "document_id": req.document_id, "result": result}


@app.post("/internal/recheck", dependencies=[Depends(require_internal_token)])
def recheck_endpoint(
    req: RecheckRequest, traceparent: str | None = Depends(incoming_trace)
):
    """
    Queue a re-check of a document after something its checks across
    documents depend on changed: a person's correction, a move, merge or
    split, an entity folder's details, or a delete (then the documents its
    checks were part of are re-checked). It runs without a model, in the
    worker, after any document job ahead of it (pipeline/recheck.py).
    """
    with document_jobs.connect() as conn:
        result = document_jobs.enqueue_recheck(
            conn, req.document_id, req.reason, traceparent=traceparent
        )
    if result == "no_such_document":
        raise HTTPException(status_code=404, detail="no such document")
    worker = getattr(app.state, "worker", None)
    if worker is not None:
        worker.wake.set()
    return {"status": "accepted", "document_id": req.document_id, "result": result}


@app.post(
    "/internal/reprocess-document", dependencies=[Depends(require_internal_token)]
)
def reprocess_document_endpoint(
    req: GenerateInsightsRequest, traceparent: str | None = Depends(incoming_trace)
):
    """
    Queue a document again even if it reached an end state, e.g. after the
    pipeline changed: a new run, whose record replaces the last one. A
    document with a job open is left to that job.
    """
    logger.info(
        "document reprocess requested",
        extra=_obs("job_requested", document_id=req.document_id, reprocess=True),
    )
    result = request_document(req.document_id, reprocess=True, traceparent=traceparent)
    if result == "no_such_document":
        raise HTTPException(status_code=404, detail="no such document")
    return {"status": "accepted", "document_id": req.document_id, "result": result}


@app.post("/internal/stop-document", dependencies=[Depends(require_internal_token)])
def stop_document_endpoint(req: StopDocumentsRequest):
    """
    Stop the processing of one document or several without deleting them.
    Called by the Go backend after it has checked access to each. Each id's
    outcome (document_jobs.stop): "stopped" (it was queued), "stopping" (it
    was running: its worker ends it within seconds), "not_running" or
    "no_such_document". Logs ids and outcomes only.
    See docs/adr/0006-durable-traceable-runs.md.
    """
    ids = req.ids()
    with document_jobs.connect() as conn:
        results = {i: document_jobs.stop(conn, i) for i in ids}
    return {"results": results}


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _replays(request: Request) -> replays.Replays:
    queue = getattr(request.app.state, "replays", None)
    if queue is None:
        # Replays run in the worker's turn; this process has no worker.
        raise HTTPException(status_code=503, detail="no worker runs replays here")
    return queue


@app.post("/internal/replay", dependencies=[Depends(require_internal_token)])
def replay_endpoint(req: ReplayRequest, request: Request):
    """
    Queue a replay of a stored step (pipeline/replay.py) for the trace
    screen, unless one is queued or running; poll GET /internal/replay/{id}
    for the result. Called by the Go backend after it has checked the step
    belongs to a document of the caller's organisation and audited the
    request. See docs/adr/0006-durable-traceable-runs.md.
    """
    if not _is_uuid(req.step_id):
        raise HTTPException(status_code=422, detail="step_id must be a step id")
    return _replays(request).request(req.step_id)


@app.get("/internal/replay/{step_id}", dependencies=[Depends(require_internal_token)])
def replay_result_endpoint(step_id: str, request: Request):
    """The replay's state, and its comparison once done; 404 when none."""
    if not _is_uuid(step_id):
        raise HTTPException(status_code=422, detail="step_id must be a step id")
    view = _replays(request).get(step_id)
    if view is None:
        raise HTTPException(status_code=404, detail="no replay of this step")
    return view


@app.post("/internal/chat", dependencies=[Depends(require_internal_token)])
def chat_endpoint(
    req: ChatRequest,
    background_tasks: BackgroundTasks,
    traceparent: str | None = Depends(incoming_trace),
):
    """
    Answer a question about a case's records, in the background.

    Called by the Go backend (POST /folders/{id}/chats) after it stored the
    question and checked the folder's organisation; the question, its
    folder and its conversation are read from the database by id, never
    taken from the request. The page polls the API for the outcome.
    See docs/adr/0017-questions-on-a-patients-records.md.
    """
    from chat import store as chat_store

    background_tasks.add_task(
        chat_store.run_turn, req.turn_id, get_db_connection, traceparent=traceparent
    )
    return {"status": "accepted"}


@app.post(
    "/internal/generate-summary",
    dependencies=[Depends(require_internal_token)],
)
def generate_summary_endpoint(
    req: GenerateSummaryRequest,
    background_tasks: BackgroundTasks,
    traceparent: str | None = Depends(incoming_trace),
):
    """
    Queue the summary of one entity folder across
    its processed documents, built by its pack. Called by the Go backend (a
    summary asked for, and after a document of the folder is reviewed,
    signed off or deleted), which checks the organisation. Plain `def` (not `async def`)
    on purpose: the DB call blocks, so FastAPI must run this in its
    threadpool or it freezes the event loop.
    """
    try:
        owner = folder_owner(req.domain)
    except KeyError:
        raise HTTPException(status_code=422, detail="unknown domain") from None
    logger.info(
        f"{owner.label} requested",
        extra=_obs("summary_requested", **{owner.key: req.owner_id}),
    )
    claim = claim_summary(owner, req.owner_id)
    if claim is not None:
        background_tasks.add_task(
            run_summary, owner, req.owner_id, claim, traceparent=traceparent
        )
    # "queued": a live run holds the summary and will build it once more
    # when it ends (claim_summary).
    return {"status": "accepted" if claim is not None else "queued"}


# -------------------------------------------------------------------
# Summary jobs: one per entity folder of any pack. The core owns the claim, the
# heartbeat, the refresh and the store, built from where the pack keeps its
# summaries; the case's pack builds the summary (domains/base.py's
# CaseSummary). See docs/adr/0018-domain-packs.md.
# -------------------------------------------------------------------
@dataclasses.dataclass(frozen=True)
class SummaryOwner:
    """
    A pack's entity folders, whose summaries every
    pack stores in folder_summaries, keyed by the folder. See
    docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """

    domain: str
    table: str = "folder_summaries"  # the summaries' table
    key: str = "folder_id"  # its owner's id column, also the documents' and the log's
    owners: str = "folders"  # the owners' table
    label: str = "folder summary"  # in log messages

    def pack(self):
        """The pack that builds this owner's summary."""
        return domains.get(self.domain)

    @property
    def only(self) -> str:
        """What else an owner must be, beyond live (an owner row `p`)."""
        return f" AND p.kind = 'entity' AND p.domain = '{self.domain}'"

    def identifiers(self, cur, owner_id: str) -> list[str]:
        """What a failure is masked with (the pack's CaseSummary.identifiers)."""
        return self.pack().summary.identifiers(cur, owner_id)

    def load_inputs(self, conn, owner_id: str) -> list:
        """The folder's documents, as the pack's summary reads them."""
        return self.pack().summary.load_inputs(conn, owner_id)


def folder_owner(domain: str) -> SummaryOwner:
    """
    The summary owner of a pack's entity folders. A pack without a summary
    has none: KeyError, as for an unknown pack.
    """
    if domains.get(domain).summary is None:
        raise KeyError(domain)
    return SummaryOwner(domain)


def summary_owners() -> list[SummaryOwner]:
    """Every summary owner: each pack's folders, in the registry's order."""
    names = [n for n in domains.names() if domains.get(n).summary is not None]
    return [folder_owner(n) for n in names]


# Whether a request may take the summary: no live run holds it, or the run
# holding it has gone stale (STALE_PROCESSING_AFTER).
_TAKEABLE = "(s.status <> 'processing' OR s.updated_at < NOW() - %(stale)s::interval)"


def _claim_sql(o: SummaryOwner) -> str:
    """
    One statement, so a run ending at the same moment can't miss the
    request: the row lock orders it before or after the run's own final
    write.

    A deleted owner's summary is never claimed, so never built again: it
    was cleared when they were deleted (db/schema.sql). See
    docs/adr/0015-patient-records-on-the-desktop.md.
    """
    return f"""
INSERT INTO {o.table} AS s ({o.key}, status, updated_at)
SELECT id, 'processing', NOW() FROM {o.owners} p
WHERE id = %({o.key})s AND deleted_at IS NULL{o.only}
ON CONFLICT ({o.key}) DO UPDATE
SET status = 'processing',
    error = NULL,
    rerun_requested = NOT {_TAKEABLE},
    updated_at = CASE WHEN {_TAKEABLE} THEN NOW() ELSE s.updated_at END
WHERE NOT EXISTS (SELECT 1 FROM {o.owners} p
                  WHERE p.id = s.{o.key} AND p.deleted_at IS NOT NULL)
RETURNING s.updated_at, s.rerun_requested
"""


def claim_summary(owner: SummaryOwner, owner_id: str) -> datetime | None:
    """
    Mark the owner's summary processing (its row, added on first request),
    unless a live run has it: one that has gone stale
    (STALE_PROCESSING_AFTER) is taken over.

    Returns the claim (the updated_at it set), or None when a live run
    holds it or there is no such owner. When a live run holds it, the
    request is not dropped: it sets rerun_requested, and that run builds
    the summary once more when it ends, because it read its inputs before
    this request (a correction or a delete may have changed them).
    Only the run holding the claim writes updated_at while it is
    processing (its heartbeat, SummaryHeartbeat), so the timestamp
    identifies this claim: a takeover sets a new one, at least
    STALE_PROCESSING_AFTER after the last heartbeat.
    """
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                _claim_sql(owner),
                {owner.key: owner_id, "stale": STALE_PROCESSING_AFTER},
            )
            row = cur.fetchone()
        conn.commit()
    finally:
        conn.close()
    if row is None or row[1]:  # no such owner, or queued behind a live run
        return None
    return row[0]


def _to_refresh_sql(o: SummaryOwner) -> str:
    """The owner of a document, if they have a summary (asked for at least
    once) and no document job left open."""
    return f"""
SELECT s.{o.key} FROM documents d
JOIN {o.table} s ON s.{o.key} = d.{o.key}
WHERE d.id = %s
  AND NOT EXISTS (
      SELECT 1 FROM jobs j JOIN documents o ON o.id = j.document_id
      WHERE o.{o.key} = d.{o.key} AND j.status IN ('queued', 'running'))
"""


def refresh_after_document(job) -> None:
    """
    After a document job (the worker's after_job): rebuild the summary of
    the document's folder, in this thread, if it already has one
    and no other document of theirs is queued or running. A summary
    someone else is building is left to that run, which builds it once
    more when it ends.
    """
    conn = get_db_connection()
    try:
        found = None
        with conn.cursor() as cur:
            for owner in summary_owners():
                cur.execute(_to_refresh_sql(owner), (job.document_id,))
                row = cur.fetchone()
                if row is not None:
                    found = owner, str(row[0])
                    break
    finally:
        conn.close()
    if found is None:
        return
    owner, owner_id = found
    claim = claim_summary(owner, owner_id)
    if claim is None:
        logger.info(
            f"{owner.label} refresh queued behind the one being built",
            extra=_obs("summary_refresh_queued", **{owner.key: owner_id},
                       document_id=job.document_id),
        )  # fmt: skip
        return
    logger.info(
        f"{owner.label} refresh after a document",
        extra=_obs(
            "summary_refresh", **{owner.key: owner_id}, document_id=job.document_id
        ),
    )
    run_summary(owner, owner_id, claim, traceparent=job.traceparent)


def _stale_sql(o: SummaryOwner) -> str:
    """
    Owners whose summary is older than what it is built from: a document
    that finished, was deleted, or had a value corrected after the summary
    was last written, with no job left open and no live build. A
    correction counts once its document is past review: until then the
    summary marks its values as awaiting review. Its time is read from the
    record, since this service's database role can't read record_reviews.
    The refresh after a job is not stored, so a process that stopped (or
    lost its database) between the two would leave the summary without
    the document for good. A deleted owner's summary is left cleared
    (docs/adr/0015-patient-records-on-the-desktop.md).
    """
    return f"""
SELECT s.{o.key} FROM {o.table} s
JOIN {o.owners} p ON p.id = s.{o.key} AND p.deleted_at IS NULL{o.only}
WHERE NOT EXISTS (
      SELECT 1 FROM jobs j JOIN documents o ON o.id = j.document_id
      WHERE o.{o.key} = s.{o.key} AND j.status IN ('queued', 'running'))
  AND (
  -- A build whose claim expired was interrupted: build again, whether or not
  -- an input changed (the claim moved updated_at past every input).
  (s.status = 'processing' AND s.updated_at < NOW() - %(stale)s::interval)
  -- A page cleared by a document moved into or out of the folder.
  OR (s.status = 'completed' AND s.html IS NULL)
  OR (s.status <> 'processing' AND EXISTS (
      SELECT 1 FROM documents d LEFT JOIN insights i ON i.document_id = d.id
      LEFT JOIN document_records r ON r.document_id = d.id
      WHERE d.{o.key} = s.{o.key}
        AND (d.deleted_at > s.updated_at
             OR (d.deleted_at IS NULL AND i.updated_at > s.updated_at)
             OR (d.deleted_at IS NULL AND i.status IN ('checks_passed', 'verified')
                 AND r.updated_at > s.updated_at
                 AND EXISTS (
                     SELECT 1 FROM jsonb_path_query(
                         r.record, 'lax $.*.corrections[*].at') AS c(at)
                     WHERE (c.at #>> '{{}}')::timestamptz > s.updated_at))))))
ORDER BY s.updated_at LIMIT 1
"""


def refresh_stale_summary() -> bool:
    """
    Rebuild one summary left behind its documents, if there is one: the
    worker's idle work, in the registry's order of packs. A build that fails
    moves updated_at on, so it is not tried again until something changes.
    """
    for owner in summary_owners():
        conn = get_db_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(_stale_sql(owner), {"stale": STALE_PROCESSING_AFTER})
                row = cur.fetchone()
        finally:
            conn.close()
        claim = claim_summary(owner, str(row[0])) if row is not None else None
        if claim is None:
            continue
        logger.info(
            f"{owner.label} refresh of one left behind its documents",
            extra=_obs("summary_refresh_stale", **{owner.key: str(row[0])}),
        )
        run_summary(owner, str(row[0]), claim)
        return True
    return False


# The summary's result and failure are written only while the run still holds
# its claim: a run that went quiet for STALE_PROCESSING_AFTER and was taken
# over must not overwrite the newer run's summary or mark it failed. Same
# rule as document jobs (document_jobs: every write conditional on the claim).
#
# If a request came in during the run (rerun_requested), the write keeps the
# row processing under a new claim (clock_timestamp: NOW() is when this
# run's transaction began) and the run builds again from fresh inputs; the
# html written meanwhile is shown until then, unless a document deleted
# during the run cleared the page (db/schema.sql): what this run read may
# hold its values, so the page stays empty until the next build. RETURNING gives the row after
# the write: status 'processing' means build again under that updated_at.
def _finish_sql(o: SummaryOwner) -> str:
    return f"""
UPDATE {o.table}
SET html = CASE WHEN rerun_requested AND html IS NULL THEN NULL ELSE %(html)s END,
    status = CASE WHEN rerun_requested THEN 'processing' ELSE 'completed' END,
    trace_id = %(trace)s,
    rerun_requested = false,
    updated_at = clock_timestamp()
WHERE {o.key} = %({o.key})s
  AND status = 'processing'
  AND updated_at = %(claim)s
RETURNING status, updated_at
"""


def _fail_sql(o: SummaryOwner) -> str:
    return f"""
UPDATE {o.table}
SET status = CASE WHEN rerun_requested THEN 'processing' ELSE 'failed' END,
    error = CASE WHEN rerun_requested THEN NULL ELSE %(error)s END,
    trace_id = %(trace)s,
    rerun_requested = false,
    updated_at = clock_timestamp()
WHERE {o.key} = %({o.key})s
  AND status = 'processing'
  AND updated_at = %(claim)s
RETURNING status, updated_at
"""


def _renew_sql(o: SummaryOwner) -> str:
    """A heartbeat: the claim's updated_at moved on, only while this run holds it."""
    return f"""
UPDATE {o.table} SET updated_at = clock_timestamp()
WHERE {o.key} = %({o.key})s
  AND status = 'processing'
  AND updated_at = %(claim)s
RETURNING updated_at
"""


class SummaryHeartbeat:
    """
    Renews a summary run's claim every `every` seconds until stopped. The
    claim is the row's updated_at, so each renewal moves it: `claim` is the
    current one, to be read once the heartbeat has stopped. A renewal that
    finds the claim gone (taken over) stops; the run's final write then
    finds it gone too. A renewal that fails (the database unreachable) is
    logged and tried again; the claim lasts STALE_PROCESSING_AFTER from the
    last one that worked.
    """

    def __init__(
        self,
        owner: SummaryOwner,
        owner_id: str,
        claim: datetime,
        *,
        every: float | None = None,
    ):
        self.owner, self.owner_id, self.claim = owner, owner_id, claim
        self.every = SUMMARY_HEARTBEAT_S if every is None else every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        return False

    def _beat(self):
        o = self.owner
        while not self._stop.wait(self.every):
            try:
                conn = get_db_connection()
                try:
                    with conn.cursor() as cur:
                        cur.execute(
                            _renew_sql(o),
                            {o.key: self.owner_id, "claim": self.claim},
                        )
                        row = cur.fetchone()
                    conn.commit()
                finally:
                    conn.close()
            except Exception:
                logger.exception(
                    f"could not renew the {o.label} claim",
                    extra=_obs("summary_claim_not_renewed", **{o.key: self.owner_id}),
                )
                continue
            if row is None:
                return  # taken over: the final write will find it gone
            self.claim = row[0]


def _next_claim(row) -> datetime | None:
    """The new claim when the final write kept the summary processing."""
    return row[1] if row is not None and row[0] == "processing" else None


def run_summary(
    owner: SummaryOwner,
    owner_id: str,
    claim: datetime,
    *,
    traceparent: str | None = None,
) -> None:
    """
    Background job: the summary of one case, built by its pack
    from the records of its processed documents. Only the overview is
    model-written, and it is shown only if it passes its check.

    `claim` is what claim_summary returned. If another run has taken the
    claim over by the time this one ends, it writes nothing and logs
    summary_claim_lost. If a request came in while it ran, it builds the
    summary again (a request can't wait for it, so this run serves it).
    Each build and its model calls are exported as spans of the request's
    trace (`traceparent`, carried here explicitly: this runs on another
    thread).
    """

    def build(claim):
        started = datetime.now(timezone.utc)
        trace_id = export.summary_trace_id(traceparent, owner.domain, started)
        done = SummaryBuild(trace_id)
        token = model_call_sink.set(done.calls.append)
        try:
            return _build_summary(owner, owner_id, claim, done)
        finally:
            model_call_sink.reset(token)
            export.export_summary(
                traceparent,
                org_id=done.org_id,
                pack=owner.domain,
                start=started,
                end=datetime.now(timezone.utc),
                status=done.status,
                calls=done.calls,
            )

    next_claim = build(claim)
    while next_claim is not None:
        logger.info(
            f"{owner.label} built again: a request came in during the run",
            extra=_obs("summary_rebuild", **{owner.key: owner_id}),
        )
        next_claim = build(next_claim)


@dataclasses.dataclass
class SummaryBuild:
    """What one build leaves for its spans."""

    trace_id: str
    org_id: str | None = None
    status: str = "failed"  # ok once the summary is stored
    calls: list[ModelCall] = dataclasses.field(default_factory=list)


def _build_summary(
    owner: SummaryOwner, owner_id: str, claim: datetime, done: SummaryBuild
) -> datetime | None:
    """
    One build under `claim`. Returns the new claim when a request came in
    meanwhile and the summary is to be built again, else None.
    """
    ids = {owner.key: owner_id}
    logger.info(f"{owner.label} started", extra=_obs("summary_started", **ids))
    llm.forget_digests()  # a model may have been pulled again since the last run
    next_claim = None
    beat = SummaryHeartbeat(owner, owner_id, claim)
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT org_id FROM {owner.owners} WHERE id = %s", (owner_id,))
            row = cur.fetchone()
            done.org_id = str(row[0]) if row else None
        with beat:  # renewed while the summary is built
            summary = owner.pack().summary
            inputs = owner.load_inputs(conn, owner_id)
            result = summary.build(inputs, now=datetime.now(timezone.utc))
        if result.overview.outcome != "shown":
            check = result.overview.check
            logger.warning(
                f"{owner.label} overview left out",
                extra=_obs(
                    "summary_overview_left_out",
                    **ids,
                    overview=result.overview.outcome,
                    unknown_numbers=check.unknown_numbers if check else None,
                    unknown_words=check.unknown_words if check else None,
                    missing_facts=check.missing_facts if check else None,
                    attempts=result.overview.attempts,
                ),
            )

        with conn.cursor() as cur:
            cur.execute(
                _finish_sql(owner),
                {
                    "html": result.html,
                    owner.key: owner_id,
                    "claim": beat.claim,
                    "trace": done.trace_id,
                },
            )
            if cur.rowcount == 0:
                raise LostClaim(f"{owner.label} claim for {owner_id} was taken over")
            next_claim = _next_claim(cur.fetchone())
        conn.commit()
        done.status = "ok"
        logger.info(
            f"{owner.label} completed",
            extra=_obs(
                "summary_completed",
                **ids,
                documents=result.documents,
                not_included=result.not_included,
                awaiting=result.awaiting,
                overview=result.overview.outcome,
                html_chars=len(result.html),
            ),
        )

    except LostClaim:
        conn.rollback()
        logger.warning(
            f"{owner.label} claim lost; result not written",
            extra=_obs("summary_claim_lost", **ids),
        )
    except Exception as e:
        logger.exception(f"{owner.label} failed", extra=_obs("summary_failed", **ids))
        try:
            conn.rollback()
            with conn.cursor() as cur:
                known = owner.identifiers(cur, owner_id)
                cur.execute(
                    _fail_sql(owner),
                    {"error": redact(str(e) or type(e).__name__, known),
                     owner.key: owner_id, "claim": beat.claim,
                     "trace": done.trace_id},
                )  # fmt: skip
                row = cur.fetchone() if cur.rowcount else None
            conn.commit()
            lost = row is None
            next_claim = _next_claim(row)
            if lost:
                logger.warning(
                    f"{owner.label} claim lost; failure not written",
                    extra=_obs("summary_claim_lost", **ids),
                )
        except Exception:
            logger.exception(
                f"could not record the failed {owner.label}",
                extra=_obs("summary_failure_not_recorded", **ids),
            )
    finally:
        conn.close()
    return next_claim
