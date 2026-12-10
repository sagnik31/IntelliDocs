"""
The AI service's span export (observability/export.py): a run's span tree
from its rows, with ids derived from the rows' uuids, the attribute keys
limited to the allowed ones, the queue dropping rather than blocking, and
an OTLP endpoint only on this machine.
See docs/adr/0006-durable-traceable-runs.md.
"""

import json
import threading
from datetime import datetime, timedelta, timezone

import pytest

import llm
from observability import export, start_run, traced, tracecontext
from observability.context import ModelCall
from test_model_calls_db import DONE
from test_observability_db import GRAPH_VERSION, MESSAGES, add_document

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN = "00f067aa0ba902b7"


class Collect:
    """A sink that keeps every batch."""

    def __init__(self):
        self.batches = []

    def write(self, spans):
        self.batches.append(spans)


@pytest.fixture
def collected():
    sink = Collect()
    exp = export.Exporter([sink])
    export.set_exporter(exp)
    yield sink, exp
    export.set_exporter(None)
    exp.close()


def keys_of(span) -> set[str]:
    return {a["key"] for a in span["attributes"]}


@pytest.mark.db
def test_a_run_exports_its_span_tree_with_derived_ids(db, model_client, collected):
    sink, exp = collected
    document_id = add_document(db)
    model_client.replies[llm.PRIMARY_MODEL] = [("reply", "stop", DONE)]

    @traced("parse")
    def parse(state):
        llm.chat(MESSAGES, max_tokens=4096)
        return {}

    parent = tracecontext.Parent(TRACE, SPAN)
    with start_run(document_id, GRAPH_VERSION, pack="medical", parent=parent) as run:
        parse({})
        run.finish("checks_passed")
    exp.flush()

    (spans,) = sink.batches
    root, step, call = spans
    with db.cursor() as cur:
        cur.execute("SELECT id FROM pipeline_steps WHERE run_id = %s", (run.id,))
        (step_id,) = cur.fetchone()
        cur.execute("SELECT id FROM pipeline_model_calls WHERE run_id = %s", (run.id,))
        (call_id,) = cur.fetchone()
    assert {s["traceId"] for s in spans} == {TRACE}
    assert root["spanId"] == tracecontext.span_id_of(run.id)
    assert root["parentSpanId"] == SPAN  # the API's client span
    assert step["spanId"] == tracecontext.span_id_of(step_id)
    assert step["parentSpanId"] == root["spanId"] and step["name"] == "parse"
    assert call["spanId"] == tracecontext.span_id_of(call_id)
    assert call["parentSpanId"] == step["spanId"]
    attrs = {a["key"]: a["value"] for a in call["attributes"]}
    assert attrs["gen_ai.operation.name"] == {"stringValue": "chat"}
    assert attrs["gen_ai.request.model"] == {"stringValue": llm.PRIMARY_MODEL}
    assert attrs["gen_ai.usage.input_tokens"] == {"intValue": "650"}
    assert attrs["intellidocs.capped"] == {"boolValue": False}
    for s in spans:
        assert keys_of(s) <= export.ALLOWED_ATTRIBUTES


@pytest.mark.db
def test_nothing_is_exported_until_the_service_configures_it(db):
    assert export.exporter() is None
    document_id = add_document(db)
    with start_run(document_id, GRAPH_VERSION, pack="medical") as run:
        run.finish("checks_passed")  # no exporter: nothing to do, no error


def test_attributes_outside_the_allowed_keys_are_dropped():
    now = datetime.now(timezone.utc)
    s = export.span(
        trace_id=TRACE,
        span_id=SPAN,
        parent_id=None,
        name="x",
        start=now,
        end=now,
        attributes={"intellidocs.node": "parse", "patient.name": "Asha", "prompt": "p"},
    )
    assert keys_of(s) == {"intellidocs.node"}
    assert "parentSpanId" not in s


def test_a_summary_build_joins_the_request_s_trace():
    now = datetime.now(timezone.utc)
    call = ModelCall("m", "primary", 10, 2, True)
    s, model = export.summary_spans(
        f"00-{TRACE}-{SPAN}-01",
        pack="medical",
        start=now,
        end=now + timedelta(seconds=1),
        status="ok",
        calls=[call],
    )
    assert (s["traceId"], s["parentSpanId"]) == (TRACE, SPAN)
    assert (model["traceId"], model["parentSpanId"]) == (TRACE, s["spanId"])
    assert model["spanId"] == tracecontext.span_id_of(call.id)
    (alone,) = export.summary_spans(
        None, pack="medical", start=now, end=now, status="ok"
    )
    assert "parentSpanId" not in alone
    assert alone["traceId"] == export.summary_trace_id(None, "medical", now)


def test_a_full_queue_drops_instead_of_blocking():
    release = threading.Event()

    class Blocked:
        def write(self, spans):
            release.wait(5)

    exp = export.Exporter([Blocked()], size=2)
    try:
        for _ in range(20):
            exp.submit([{"spanId": "x"}])
        assert exp.dropped > 0
    finally:
        release.set()
        exp.close()


def test_a_failing_sink_never_raises():
    class Broken:
        def write(self, spans):
            raise OSError("disk full")

    exp = export.Exporter([Broken()])
    exp.submit([{"spanId": "x"}])
    exp.flush()
    assert exp.failed == 1
    exp.close()


def test_the_file_sink_writes_otlp_json_lines_and_rotates(tmp_path):
    path = tmp_path / "logs" / "spans-ai.jsonl"
    sink = export.FileSink(str(path), max_bytes=400)
    now = datetime.now(timezone.utc)
    one = export.span(
        trace_id=TRACE, span_id=SPAN, parent_id=None, name="x", start=now,
        end=now, attributes={"intellidocs.node": "parse"},
    )  # fmt: skip
    for _ in range(4):
        sink.write([one])
    line = json.loads(path.read_text("utf-8").splitlines()[0])
    resource = line["resourceSpans"][0]
    assert resource["resource"]["attributes"][0]["key"] == "service.name"
    assert resource["scopeSpans"][0]["spans"][0]["spanId"] == SPAN
    assert (tmp_path / "logs" / "spans-ai.jsonl.1").exists()


@pytest.mark.parametrize(
    "ok",
    ["http://127.0.0.1:4318/v1/traces", "http://localhost:4318", "http://[::1]:4318"],
)
def test_a_loopback_otlp_endpoint_is_accepted(ok):
    export.check_loopback(ok)


@pytest.mark.parametrize(
    "bad",
    [
        "https://collector.example.com/v1/traces",
        "http://10.0.0.5:4318",
        "ftp://127.0.0.1",
        "",
    ],
)
def test_an_otlp_endpoint_off_this_machine_is_refused(bad):
    with pytest.raises(ValueError):
        export.check_loopback(bad)
    if bad:  # an empty setting means no endpoint
        with pytest.raises(ValueError):
            export.configure({export.OTLP_ENDPOINT_ENV: bad})


def test_the_span_file_defaults_beside_the_log_file(tmp_path):
    exp = export.configure({}, log_file=str(tmp_path / "intellidocs.jsonl"))
    try:
        (sink,) = exp.sinks
        assert sink.path == str(tmp_path / "spans-ai.jsonl")
        off = export.configure({export.SPANS_FILE_ENV: "off"}, log_file="x.jsonl")
        assert off.sinks == []
    finally:
        export.exporter().close()
        export.set_exporter(None)
