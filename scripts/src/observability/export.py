"""
The AI service's spans, exported in OTLP JSON shape: a run and its steps
and model calls (read from their rows when the run ends), a chat question
and its model calls (when it ends), and a summary build with its model calls
and a re-check (they have no rows of their own). Each joins the trace of the
API request that started it.

- Span ids: a run's, a step's, a question's or a model call's is
  tracecontext.span_id_of(its row's uuid), so the tree can be rebuilt from
  the rows alone.
- What a span carries is limited to ALLOWED_ATTRIBUTES: ids, the pack,
  node, status, attempt and page, and for a model call the OpenTelemetry
  gen_ai names (operation, provider, model, token counts), its role and
  whether it was capped. Never a prompt, a reply, a value or a name.
- Sinks: a JSON-lines file (INTELLIDOCS_SPANS_FILE, by default
  spans-ai.jsonl beside the service's log file; "off" for none), rotated at
  a size cap, and OTLP/HTTP JSON to INTELLIDOCS_OTLP_ENDPOINT, which must
  be on this machine: nothing leaves it.
- The spans no row holds (a summary build's, a re-check's) also go to the
  trace_spans table (DatabaseSink), with their organisation: the app's trace
  view derives the others from their rows (db/schema.sql, trace_row_spans).
- The metrics (observability/metrics.py) go through the same queue, to a
  file beside the spans file and to /v1/metrics of the same collector.
- Export runs on its own thread through a bounded queue. A full queue drops
  spans and counts them, and an export never fails a run, a question or a
  request. Nothing is exported until the service configures the exporter
  (configure()), so tests and the eval runner export nothing.

See docs/adr/0006-durable-traceable-runs.md.
"""

import hashlib
import ipaddress
import json
import logging
import os
import queue
import threading
import urllib.request
from datetime import datetime
from urllib.parse import urlparse

from observability import metrics, tracecontext

logger = logging.getLogger("intellidocs.export")

SERVICE_NAME = "intellidocs-ai"
SPANS_FILE_ENV = "INTELLIDOCS_SPANS_FILE"
OTLP_ENDPOINT_ENV = "INTELLIDOCS_OTLP_ENDPOINT"
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_QUEUE = 1024

KIND_INTERNAL, KIND_SERVER, KIND_CLIENT = 1, 2, 3

ALLOWED_ATTRIBUTES = frozenset(
    {
        "intellidocs.document_id",
        "intellidocs.run_id",
        "intellidocs.turn_id",
        "intellidocs.pack",
        "intellidocs.pack_version",
        "intellidocs.graph_version",
        "intellidocs.end_state",
        "intellidocs.node",
        "intellidocs.status",
        "intellidocs.attempt",
        "intellidocs.page",
        "intellidocs.model_role",
        "intellidocs.capped",
        "intellidocs.job_id",
        "intellidocs.reason",
        "gen_ai.operation.name",
        "gen_ai.provider.name",
        "gen_ai.request.model",
        "gen_ai.usage.input_tokens",
        "gen_ai.usage.output_tokens",
    }
)


# -------------------------------------------------------------------
# Spans
# -------------------------------------------------------------------
def _nanos(when: datetime | None) -> str:
    return str(int(when.timestamp() * 1_000_000_000)) if when else "0"


def _attr(key: str, value) -> dict:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    return {"key": key, "value": {"stringValue": str(value)}}


def span(
    *,
    trace_id: str,
    span_id: str,
    parent_id: str | None,
    name: str,
    start: datetime | None,
    end: datetime | None,
    attributes: dict,
    kind: int = KIND_INTERNAL,
    error: bool = False,
) -> dict:
    """One OTLP JSON span; attributes outside ALLOWED_ATTRIBUTES are dropped."""
    out = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": name,
        "kind": kind,
        "startTimeUnixNano": _nanos(start),
        "endTimeUnixNano": _nanos(end or start),
        "attributes": [
            _attr(k, v)
            for k, v in attributes.items()
            if k in ALLOWED_ATTRIBUTES and v is not None
        ],
    }
    if parent_id:
        out["parentSpanId"] = parent_id
    if error:
        out["status"] = {"code": 2}
    return out


def _model_call_span(trace_id, parent_id, row) -> dict:
    (call_id, started, ended, provider, model, role, status, tokens_in, tokens_out) = (
        row
    )
    operation = "embeddings" if role == "router" else "chat"
    return span(
        trace_id=trace_id,
        span_id=tracecontext.span_id_of(call_id),
        parent_id=parent_id,
        name=f"{operation} {model}",
        kind=KIND_CLIENT,
        start=started,
        end=ended,
        error=status == "failed",
        attributes={
            "gen_ai.operation.name": operation,
            "gen_ai.provider.name": provider,
            "gen_ai.request.model": model,
            "gen_ai.usage.input_tokens": tokens_in,
            "gen_ai.usage.output_tokens": tokens_out,
            "intellidocs.model_role": role,
            "intellidocs.capped": status == "capped",
            "intellidocs.status": status,
        },
    )


_CALL_COLUMNS = (
    "id, started_at, ended_at, provider, model, role, status,"
    " input_tokens, output_tokens"
)


def run_spans(cur, run_id: str) -> list[dict]:
    """A run's span tree: the run, its steps and their model calls."""
    cur.execute(
        "SELECT trace_id, parent_span_id, document_id, pack, pack_version,"
        " graph_version, end_state, started_at, ended_at"
        " FROM pipeline_runs WHERE id = %s",
        (run_id,),
    )
    row = cur.fetchone()
    if row is None:
        return []
    trace_id, parent, document_id, pack, pack_version, graph, end, start, stop = row
    root = tracecontext.span_id_of(run_id)
    spans = [
        span(
            trace_id=trace_id,
            span_id=root,
            parent_id=parent,
            name="pipeline run",
            start=start,
            end=stop,
            error=end == "failed",
            attributes={
                "intellidocs.run_id": str(run_id),
                "intellidocs.document_id": str(document_id),
                "intellidocs.pack": pack,
                "intellidocs.pack_version": pack_version,
                "intellidocs.graph_version": graph,
                "intellidocs.end_state": end,
            },
        )
    ]
    cur.execute(
        "SELECT id, parent_step_id, node, status, attempt, page, started_at,"
        " ended_at FROM pipeline_steps WHERE run_id = %s ORDER BY seq",
        (run_id,),
    )
    for step_id, parent_step, node, status, attempt, page, s0, s1 in cur.fetchall():
        spans.append(
            span(
                trace_id=trace_id,
                span_id=tracecontext.span_id_of(step_id),
                parent_id=(
                    tracecontext.span_id_of(parent_step) if parent_step else root
                ),
                name=node,
                start=s0,
                end=s1,
                error=status == "failed",
                attributes={
                    "intellidocs.node": node,
                    "intellidocs.status": status,
                    "intellidocs.attempt": attempt,
                    "intellidocs.page": page,
                },
            )
        )
    cur.execute(
        f"SELECT step_id, {_CALL_COLUMNS} FROM pipeline_model_calls"
        " WHERE run_id = %s ORDER BY started_at, seq",
        (run_id,),
    )
    for step_id, *call in cur.fetchall():
        spans.append(_model_call_span(trace_id, tracecontext.span_id_of(step_id), call))
    return spans


def _trace_of(traceparent: str | None, row_id) -> tuple[str, str | None]:
    """The trace and parent span of work a request started; a trace derived
    from the row's id when no traceparent came with it."""
    parent = tracecontext.parse(traceparent)
    if parent is not None:
        return parent.trace_id, parent.span_id
    return hashlib.sha256(f"trace:{row_id}".encode()).hexdigest()[:32], None


def chat_spans(cur, turn_id: str) -> list[dict]:
    """A chat question's spans: the question and its model calls."""
    cur.execute(
        "SELECT traceparent, status, started_at, ended_at FROM chat_turns"
        " WHERE id = %s",
        (turn_id,),
    )
    row = cur.fetchone()
    if row is None:
        return []
    traceparent, status, start, stop = row
    trace_id, parent = _trace_of(traceparent, turn_id)
    root = tracecontext.span_id_of(turn_id)
    spans = [
        span(
            trace_id=trace_id,
            span_id=root,
            parent_id=parent,
            name="chat question",
            start=start,
            end=stop,
            error=status == "failed",
            attributes={
                "intellidocs.turn_id": str(turn_id),
                "intellidocs.status": status,
            },
        )
    ]
    cur.execute(
        f"SELECT {_CALL_COLUMNS} FROM chat_model_calls WHERE turn_id = %s ORDER BY seq",
        (turn_id,),
    )
    spans += [_model_call_span(trace_id, root, call) for call in cur.fetchall()]
    return spans


def _summary_span_id(pack: str, start: datetime) -> str:
    return tracecontext.span_id_of(f"summary:{pack}:{start.isoformat()}")


def summary_trace_id(traceparent: str | None, pack: str, start: datetime) -> str:
    """The trace a summary build's spans are in, kept on the summary's row."""
    return _trace_of(traceparent, _summary_span_id(pack, start))[0]


def summary_spans(
    traceparent: str | None,
    *,
    pack: str,
    start: datetime,
    end: datetime,
    status: str,
    calls=(),
) -> list[dict]:
    """
    A summary build in the trace of the request that asked: its span, and
    one for each model call it made (`calls`, observability.context.ModelCall).
    """
    span_id = _summary_span_id(pack, start)
    trace_id, parent = _trace_of(traceparent, span_id)
    build = span(
        trace_id=trace_id,
        span_id=span_id,
        parent_id=parent,
        name="summary build",
        start=start,
        end=end,
        error=status == "failed",
        attributes={"intellidocs.pack": pack, "intellidocs.status": status},
    )
    return [build] + [
        _model_call_span(
            trace_id,
            span_id,
            (
                c.id,
                c.started_at,
                c.ended_at,
                c.provider,
                c.model,
                c.role,
                c.status,
                c.prompt_tokens,
                c.completion_tokens,
            ),
        )  # fmt: skip
        for c in calls
    ]


def recheck_span(
    traceparent: str | None,
    *,
    job_id: str,
    document_id: str,
    reason: str | None,
    start: datetime,
    end: datetime,
    status: str,
) -> dict:
    """A re-check job: one span in the trace of the request that queued it,
    so the trace shows why a document's status changed."""
    span_id = tracecontext.span_id_of(job_id)
    trace_id, parent = _trace_of(traceparent, job_id)
    return span(
        trace_id=trace_id,
        span_id=span_id,
        parent_id=parent,
        name="recheck",
        start=start,
        end=end,
        error=status == "failed",
        attributes={
            "intellidocs.job_id": str(job_id),
            "intellidocs.document_id": str(document_id),
            "intellidocs.reason": reason,
            "intellidocs.status": status,
        },
    )


def otlp(spans: list[dict], service: str = SERVICE_NAME) -> dict:
    """The OTLP/JSON export request for spans."""
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": [_attr("service.name", service)]},
                "scopeSpans": [{"scope": {"name": "intellidocs"}, "spans": spans}],
            }
        ]
    }


# -------------------------------------------------------------------
# Sinks and the queue
# -------------------------------------------------------------------
class FileSink:
    """Each batch as one OTLP JSON line, the file rotated at max_bytes."""

    def __init__(self, path: str, max_bytes: int = DEFAULT_MAX_BYTES):
        self.path, self.max_bytes = path, max_bytes

    def write(self, spans: list[dict]) -> None:
        self._append(self.path, otlp(spans))

    def write_metrics(self, payload: dict) -> None:
        self._append(metrics_path(self.path), payload)

    def _append(self, path: str, payload: dict) -> None:
        line = json.dumps(payload, separators=(",", ":")) + "\n"
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        try:
            if os.path.getsize(path) + len(line) > self.max_bytes:
                os.replace(path, path + ".1")
        except OSError:
            pass  # no file yet
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)


def metrics_path(spans_path: str) -> str:
    """The metrics file beside a spans file: "spans" in its name becomes
    "metrics"; any other name gets a metrics- prefix."""
    folder, name = os.path.split(spans_path)
    if "spans" in name:
        name = name.replace("spans", "metrics", 1)
    else:
        name = f"metrics-{name}"
    return os.path.join(folder, name)


def metrics_endpoint(traces_endpoint: str) -> str | None:
    """The metrics URL beside a traces URL: /v1/traces at the end becomes
    /v1/metrics. None for a URL with another path, which gets spans only."""
    if not traces_endpoint.endswith("/v1/traces"):
        return None
    return traces_endpoint.removesuffix("/v1/traces") + "/v1/metrics"


def check_loopback(endpoint: str) -> None:
    """Refuse an OTLP endpoint that is not http(s) on this machine."""
    url = urlparse(endpoint)
    if url.scheme not in ("http", "https") or not url.hostname:
        raise ValueError(
            f"{OTLP_ENDPOINT_ENV} must be an http(s) URL, not {endpoint!r}"
        )
    host = url.hostname
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise ValueError(
        f"{OTLP_ENDPOINT_ENV} must be on this machine (localhost, 127.0.0.1 or"
        f" ::1), not {host!r}: spans never leave it"
    )


class HttpSink:
    """Each batch posted as OTLP/HTTP JSON to a collector on this machine."""

    def __init__(self, endpoint: str, timeout: float = 5.0):
        check_loopback(endpoint)
        self.endpoint, self.timeout = endpoint, timeout

    def write(self, spans: list[dict]) -> None:
        self._post(self.endpoint, otlp(spans))

    def write_metrics(self, payload: dict) -> None:
        endpoint = metrics_endpoint(self.endpoint)
        if endpoint is not None:
            self._post(endpoint, payload)

    def _post(self, endpoint: str, payload: dict) -> None:
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout):  # noqa: S310
            pass


class OrgSpans(list):
    """A batch of spans no row holds, with the organisation they belong to."""

    def __init__(self, spans, org_id: str):
        super().__init__(spans)
        self.org_id = org_id


_KINDS = {KIND_INTERNAL: "internal", KIND_SERVER: "server", KIND_CLIENT: "client"}


def _plain(value: dict):
    """An OTLP attribute value as plain JSON."""
    ((kind, v),) = value.items()
    return int(v) if kind == "intValue" else v


class DatabaseSink:
    """
    The OrgSpans batches, into trace_spans for the app's trace view; any
    other batch is derived from its rows there, so it is left out. `connect`
    opens a connection, used for one batch.
    """

    TIMEOUT_MS = 5000

    def __init__(self, connect):
        self.connect = connect

    def write(self, spans: list[dict]) -> None:
        if not isinstance(spans, OrgSpans):
            return
        rows = [
            (
                s["traceId"], s["spanId"], s.get("parentSpanId"), spans.org_id,
                s["name"], _KINDS[s["kind"]],
                int(s["startTimeUnixNano"]) / 1e9, int(s["endTimeUnixNano"]) / 1e9,
                "failed" if "status" in s else "ok",
                json.dumps({a["key"]: _plain(a["value"]) for a in s["attributes"]}),
            )
            for s in spans
        ]  # fmt: skip
        conn = self.connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"SET LOCAL statement_timeout = {self.TIMEOUT_MS}")
                cur.executemany(
                    "INSERT INTO trace_spans (trace_id, span_id, parent_span_id,"
                    " org_id, service, name, kind, started_at, ended_at, status,"
                    " attributes) VALUES (%s, %s, %s, %s, 'ai', %s, %s,"
                    " to_timestamp(%s), to_timestamp(%s), %s, %s::jsonb)"
                    " ON CONFLICT DO NOTHING",
                    rows,
                )
            conn.commit()
        finally:
            conn.close()

    def write_metrics(self, payload: dict) -> None:
        """Metrics are not kept in the database: the metrics page counts rows."""


class Exporter:
    """A bounded queue drained by one thread into the sinks."""

    def __init__(self, sinks: list, size: int = DEFAULT_QUEUE):
        self.sinks = sinks
        self.queue: queue.Queue = queue.Queue(maxsize=size)
        self.dropped = 0
        self.failed = 0
        self.metrics = metrics.Registry()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def submit(self, spans: list[dict]) -> None:
        """Queue a batch, or drop it when the queue is full; never blocks."""
        if not spans:
            return
        self.metrics.observe(spans)
        try:
            self.queue.put_nowait(spans)
        except queue.Full:
            self.dropped += len(spans)

    def submit_metrics(self, payload: dict) -> None:
        """Queue a metrics report, or skip it when the queue is full: the
        counts are cumulative, so the next report has them."""
        try:
            self.queue.put_nowait(payload)
        except queue.Full:
            pass

    def _run(self) -> None:
        while True:
            batch = self.queue.get()
            if batch is None:
                self.queue.task_done()
                return
            for sink in self.sinks:
                try:
                    if isinstance(batch, dict):  # a metrics report
                        sink.write_metrics(batch)
                    else:
                        sink.write(batch)
                except Exception:
                    self.failed += 1
            self.queue.task_done()

    def flush(self) -> None:
        """Wait until every queued batch is written."""
        self.queue.join()

    def close(self) -> None:
        self.queue.put(None)
        self._thread.join(timeout=5)


_EXPORTER: Exporter | None = None


def configure(
    environ=os.environ, *, log_file: str | None = None, connect=None
) -> Exporter:
    """
    Start the service's exporter from its settings; `connect` opens a
    database connection for the spans the app's trace view needs stored. A non-loopback OTLP
    endpoint raises ValueError, so the service refuses to start.
    """
    global _EXPORTER
    sinks: list = []
    beside_log = (
        os.path.join(os.path.dirname(os.path.abspath(log_file)), "spans-ai.jsonl")
        if log_file
        else ""
    )
    path = environ.get(SPANS_FILE_ENV, "").strip() or beside_log
    if path and path != "off":
        sinks.append(FileSink(path))
    endpoint = environ.get(OTLP_ENDPOINT_ENV, "").strip()
    if endpoint:
        sinks.append(HttpSink(endpoint))
    if connect is not None:
        sinks.append(DatabaseSink(connect))
    if _EXPORTER is not None:
        _EXPORTER.close()
    _EXPORTER = Exporter(sinks)
    return _EXPORTER


def exporter() -> Exporter | None:
    return _EXPORTER


def set_exporter(value: Exporter | None) -> None:
    """Replace the exporter (tests)."""
    global _EXPORTER
    _EXPORTER = value


def _export(build, *args) -> None:
    """Build spans and queue them; any failure is logged, never raised."""
    current = _EXPORTER
    if current is None:
        return
    try:
        current.submit(build(*args))
    except Exception:
        logger.warning(
            "span export failed", extra={"obs": {"event": "span_export_failed"}}
        )


def export_run(cur, run_id: str) -> None:
    """Queue a run's spans (called when the run ends)."""
    _export(run_spans, cur, run_id)


def export_chat(cur, turn_id: str) -> None:
    """Queue a chat question's spans (called when it ends)."""
    _export(chat_spans, cur, turn_id)


def _of_org(spans: list[dict], org_id: str | None) -> list[dict]:
    """The batch marked with its organisation; unmarked, so not stored in the
    database, when that isn't known (its owner's row is gone)."""
    return OrgSpans(spans, org_id) if org_id else spans


def export_summary(traceparent: str | None, *, org_id: str | None, **kw) -> None:
    """Queue a summary build's spans."""
    _export(lambda: _of_org(summary_spans(traceparent, **kw), org_id))


def export_recheck(traceparent: str | None, *, org_id: str | None, **kw) -> None:
    """Queue a re-check job's span."""
    _export(lambda: _of_org([recheck_span(traceparent, **kw)], org_id))
