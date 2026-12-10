"""
The AI service's metrics (observability/metrics.py): what is counted from
the spans and from the database, the attribute keys limited to the allowed
ones, the report's way through the exporter, and the live state the API's
metrics page reads. See docs/adr/0006-durable-traceable-runs.md.
"""

import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import document_jobs
import insights_service
import model_health
from db_rows import add_case, add_document
from domains import get, names
from observability import export, metrics
from pipeline import signals

T0 = datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc)
DOC = "11111111-2222-3333-4444-555555555555"
TOKEN = "an-internal-token-long-enough-to-pass"


def a_span(seconds, **attributes):
    keys = {k.replace("__", "."): v for k, v in attributes.items()}
    return export.span(trace_id="a" * 32, span_id="b" * 16, parent_id=None, name="x",
                       start=T0, end=T0 + timedelta(seconds=seconds),
                       attributes=keys)  # fmt: skip


def a_call(seconds, role="primary", status="ok", tokens=(650, 12)):
    return a_span(seconds, gen_ai__operation__name="chat",
                  gen_ai__provider__name="ollama", gen_ai__request__model="m",
                  gen_ai__usage__input_tokens=tokens[0],
                  gen_ai__usage__output_tokens=tokens[1],
                  intellidocs__model_role=role, intellidocs__status=status)  # fmt: skip


def by_name(found) -> dict:
    return {m["name"]: m for m in found}


def points(metric) -> list[dict]:
    (kind,) = {"histogram", "sum", "gauge"} & set(metric)
    return metric[kind]["dataPoints"]


def attrs(point) -> dict:
    return {a["key"]: a["value"]["stringValue"] for a in point["attributes"]}


def test_calls_and_steps_are_counted_from_their_spans():
    registry = metrics.Registry(started=0)
    registry.observe([
        a_call(1.0), a_call(200.0), a_call(3.0, role="fallback", status="capped"),
        a_span(2.0, intellidocs__node="parse", intellidocs__status="ok",
               intellidocs__page=1),
        a_span(60.0, intellidocs__run_id=DOC, intellidocs__document_id=DOC),
    ])  # fmt: skip
    found = by_name(registry.metrics(60))

    (calls,) = points(found["gen_ai.client.operation.duration"])
    assert calls["count"] == "3" and calls["sum"] == 204.0
    assert len(calls["bucketCounts"]) == len(calls["explicitBounds"]) + 1
    assert sum(int(n) for n in calls["bucketCounts"]) == 3
    tokens = {
        attrs(p)["gen_ai.token.type"]: p["sum"]
        for p in points(found["gen_ai.client.token.usage"])
    }
    assert tokens == {"input": 1950.0, "output": 36.0}
    (step,) = points(found["intellidocs.step.duration"])
    assert attrs(step) == {"intellidocs.node": "parse", "intellidocs.status": "ok"}
    counted = {
        (attrs(p)["intellidocs.model_role"], attrs(p)["intellidocs.status"]): p["asInt"]
        for p in points(found["intellidocs.model.calls"])
    }
    assert counted == {("primary", "ok"): "2", ("fallback", "capped"): "1"}


def test_no_metric_carries_an_id_or_a_key_outside_the_allowed_ones():
    registry = metrics.Registry(started=0)
    registry.observe([a_call(1.0), a_span(1.0, intellidocs__node="parse",
                                          intellidocs__document_id=DOC)])  # fmt: skip
    found = registry.metrics(60)
    found.append(metrics.gauge("g", [({"intellidocs.document_id": DOC}, 1)], 60))
    assert DOC not in json.dumps(found)
    for m in found:
        for p in points(m):
            assert set(attrs(p)) <= metrics.ALLOWED_METRIC_ATTRIBUTES


@pytest.mark.db
def test_the_queue_and_decisions_are_counted_in_the_database(db):
    case = add_case(db)
    first, second = add_document(db, case), add_document(db, case, "/y")
    now = datetime.now(timezone.utc)
    with db.cursor() as cur:
        cur.execute("DELETE FROM jobs")
        cur.execute("INSERT INTO jobs (document_id, created_at) VALUES (%s, %s)",
                    (first, now - timedelta(minutes=10)))  # fmt: skip
        for doc, outcome, at in ((first, "folder", now), (second, "folder", now),
                                 (second, "new_folder", now - timedelta(days=1))):  # fmt: skip
            cur.execute("INSERT INTO decisions (document_id, kind, outcome,"
                        " decided_by, created_at) VALUES (%s, 'file', %s, 'rule', %s)",
                        (doc, outcome, at))  # fmt: skip
        started = (now - timedelta(hours=1)).timestamp()
        found = by_name(metrics.database_metrics(cur, now.timestamp(), started))

    jobs = {tuple(attrs(p).values()): p["asInt"]
            for p in points(found["intellidocs.queue.jobs"])}  # fmt: skip
    assert jobs == {("process", "queued"): "1", ("process", "running"): "0",
                    ("recheck", "queued"): "0", ("recheck", "running"): "0"}  # fmt: skip
    age = {attrs(p)["intellidocs.kind"]: int(p["asInt"])
           for p in points(found["intellidocs.queue.oldest_age"])}  # fmt: skip
    assert 600 <= age["process"] < 660 and age["recheck"] == 0
    (filed,) = points(found["intellidocs.filings"])
    assert filed["asInt"] == "2"
    assert attrs(filed) == {"intellidocs.outcome": "folder",
                            "intellidocs.decided_by": "rule"}  # fmt: skip
    assert "intellidocs.routes" not in found


def test_a_report_goes_to_the_metrics_file_even_without_the_database(tmp_path):
    exp = export.Exporter([export.FileSink(str(tmp_path / "spans-ai.jsonl"))])
    exp.submit([a_call(1.0)])
    model_health.failed("m", "primary", TimeoutError())

    def no_database():
        raise OSError("down")

    metrics.report(exp, no_database, export.SERVICE_NAME)
    exp.flush()
    exp.close()
    (line,) = (tmp_path / "metrics-ai.jsonl").read_text(encoding="utf-8").splitlines()
    (resource,) = json.loads(line)["resourceMetrics"]
    found = by_name(resource["scopeMetrics"][0]["metrics"])
    assert set(found) == {
        "gen_ai.client.operation.duration",
        "gen_ai.client.token.usage",
        "intellidocs.model.calls",
        "intellidocs.model.breaker.state",
        "intellidocs.export.dropped",
        "intellidocs.export.failed",
    }
    assert exp.failed == 0


@pytest.mark.parametrize(
    "traces, expected",
    [
        ("http://127.0.0.1:4318/v1/traces", "http://127.0.0.1:4318/v1/metrics"),
        ("http://127.0.0.1:4318/custom", None),
    ],
)
def test_the_metrics_endpoint_is_beside_the_traces(traces, expected):
    assert export.metrics_endpoint(traces) == expected


def test_the_live_state_names_the_breakers_the_job_and_the_exporter(monkeypatch):
    monkeypatch.setattr(insights_service, "INTERNAL_API_TOKEN", TOKEN)
    for _ in range(model_health.FAILURES):
        model_health.failed("m", "primary", TimeoutError())
    client = TestClient(insights_service.app)
    assert client.get("/internal/metrics/live").status_code == 401

    monkeypatch.setattr(insights_service.app.state, "worker",
                        SimpleNamespace(running="recheck"), raising=False)  # fmt: skip
    body = client.get(
        "/internal/metrics/live", headers={"X-Internal-Token": TOKEN}
    ).json()
    (breaker,) = body["breakers"]
    assert breaker["model"] == "m" and breaker["state"] == "open"
    assert breaker["consecutive_failures"] == model_health.FAILURES
    assert breaker["retry_in_s"] > 0
    assert body["worker"] == {"state": "running", "job": "recheck"}
    assert body["exporter"] is None
    assert metrics.live(None, None)["worker"] == {"state": "off", "job": None}


def test_a_worker_says_what_it_is_running(monkeypatch):
    seen = []
    worker = document_jobs.Worker(idle=lambda: seen.append(worker.running))
    worker._idle()
    assert seen == ["idle_work"]


def test_the_signals_that_send_to_review_are_told_by_their_id():
    """The metrics_runs view picks them by id, LC- and a number."""
    rows = [*signals.CORE_SIGNALS]
    for name in names():
        rows += get(name).signal_rows
    assert len(rows) > len(signals.CORE_SIGNALS)
    for s in rows:
        routing = s.kind is signals.Kind.ROUTING
        assert bool(re.fullmatch(r"LC-[0-9]+", s.id)) == routing, s.id
