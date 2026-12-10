"""
Traces in the app: the spans the AI service stores (a summary build's and a
re-check's, observability/export.py's DatabaseSink), and the view that
derives the others from their rows, which must give what the exporter gives.
See docs/adr/0006-durable-traceable-runs.md.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import document_jobs
import insights_service as service
import llm
from chat import store as chat_store
from observability import export, start_run, traced, tracecontext
from test_chat_store import ask
from test_folder_summaries import FINANCE, filed_invoice, vendor_folder
from test_model_calls_db import DONE
from test_observability_db import GRAPH_VERSION, MESSAGES, add_document

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN = "00f067aa0ba902b7"
PARENT = f"00-{TRACE}-{SPAN}-01"
IDS = json.loads(
    (Path(__file__).parents[2] / "db" / "trace-ids.json").read_text("utf-8")
)
COLUMNS = (
    "trace_id, span_id, parent_span_id, name, kind, started_at, ended_at,"
    " status, attributes"
)


@pytest.fixture
def stored(db):
    """The exporter as the service runs it, with the database sink only."""
    exp = export.Exporter([export.DatabaseSink(service.get_db_connection)])
    export.set_exporter(exp)
    yield exp
    export.set_exporter(None)
    exp.close()


def rows(db, table, where="true", args=()):
    with db.cursor() as cur:
        cur.execute(
            f"SELECT {COLUMNS} FROM {table} WHERE {where} ORDER BY started_at, name",
            args,
        )
        return cur.fetchall()


def as_row(s: dict) -> tuple:
    """An exported span as the view shows it, without its times."""
    attrs = {a["key"]: export._plain(a["value"]) for a in s["attributes"]}
    return (
        s["traceId"], s["spanId"], s.get("parentSpanId"), s["name"],
        export._KINDS[s["kind"]], "failed" if "status" in s else "ok", attrs,
    )  # fmt: skip


def from_view(row) -> tuple:
    trace, span, parent, name, kind, _, _, status, attrs = row
    return trace, span, parent, name, kind, status, attrs


def test_ids_derived_from_rows_match_the_shared_fixture():
    for key, span_id in IDS["spans"].items():
        assert tracecontext.span_id_of(key) == span_id
    for key, trace_id in IDS["traces"].items():
        assert export._trace_of(None, key) == (trace_id, None)


@pytest.mark.db
def test_the_view_derives_the_spans_a_run_exports(db, model_client):
    document_id = add_document(db)
    model_client.replies[llm.PRIMARY_MODEL] = [("reply", "stop", DONE)]

    @traced("parse")
    def parse(state):
        llm.chat(MESSAGES, max_tokens=4096)
        return {}

    parent = tracecontext.Parent(TRACE, SPAN)
    with start_run(document_id, GRAPH_VERSION, pack="medical", parent=parent) as run:
        parse({})
        run.finish("failed")
    with db.cursor() as cur:
        exported = {s["spanId"]: as_row(s) for s in export.run_spans(cur, run.id)}
    derived = {r[1]: from_view(r) for r in rows(db, "trace_row_spans")}
    assert len(derived) == 3 and derived.keys() == exported.keys()
    for span_id, row in derived.items():
        want = exported[span_id]
        assert row[:6] == want[:6]
        # The view's steps and calls also name their run, for the app's link.
        assert row[6] == {**want[6], "intellidocs.run_id": str(run.id)}
        assert row[6].keys() <= export.ALLOWED_ATTRIBUTES


@pytest.mark.db
@pytest.mark.parametrize("traceparent", [PARENT, None])
def test_the_view_derives_the_spans_a_question_exports(db, traceparent):
    _, turn = ask(db, vendor_folder(db))
    with service.get_db_connection() as conn:
        assert chat_store.claim(conn, str(turn), traceparent) is not None
        conn.commit()
    (row,) = rows(db, "trace_row_spans")
    assert row[7] == "running" and row[6] is None
    with db.cursor() as cur:
        (exported,) = export.chat_spans(cur, str(turn))
    assert from_view(row)[:5] == as_row(exported)[:5]


@pytest.mark.db
def test_a_job_s_wait_ends_when_it_is_first_claimed(db):
    document_id = add_document(db)
    document_jobs.enqueue(db, document_id, traceparent=PARENT)
    (waiting,) = rows(db, "trace_row_spans")
    assert (waiting[3], waiting[6], waiting[7]) == ("queue wait", None, "running")
    job = document_jobs.claim_next(db, "w1")
    (first,) = rows(db, "trace_row_spans")
    assert first[:3] == (TRACE, tracecontext.span_id_of(f"wait:{job.id}"), SPAN)
    assert first[7] == "ok" and first[6] >= first[5]
    with db.cursor() as cur:
        cur.execute("UPDATE jobs SET lease_until = now() - interval '1 minute'")
    assert document_jobs.claim_next(db, "w2").id == job.id  # taken over
    assert rows(db, "trace_row_spans") == [first]


@pytest.mark.db
def test_a_summary_build_is_stored_with_its_model_calls(db, model_client, stored):
    folder = vendor_folder(db)
    for doc_id in ("i02", "i06"):
        filed_invoice(db, folder, doc_id)
    model_client.replies[llm.PRIMARY_MODEL] = ["x"] * 4
    claim = service.claim_summary(FINANCE, folder)
    service.run_summary(FINANCE, folder, claim, traceparent=PARENT)
    stored.flush()
    assert stored.failed == 0
    spans = rows(db, "trace_spans")
    (build,) = [s for s in spans if s[3] == "summary build"]
    calls = [s for s in spans if s is not build]
    assert build[:3] == (TRACE, build[1], SPAN) and build[7] == "ok"
    assert calls and all(c[2] == build[1] and c[4] == "client" for c in calls)
    for s in spans:
        assert s[8].keys() <= export.ALLOWED_ATTRIBUTES
    with db.cursor() as cur:
        cur.execute(
            "SELECT s.trace_id, f.org_id = (SELECT min(org_id::text)::uuid"
            " FROM trace_spans) FROM folder_summaries s"
            " JOIN folders f ON f.id = s.folder_id WHERE folder_id = %s",
            (folder,),
        )
        assert cur.fetchone() == (TRACE, True)


@pytest.mark.db
def test_a_failed_summary_build_is_stored_as_failed(db, stored):
    folder = vendor_folder(db)  # no document: nothing to build from
    claim = service.claim_summary(FINANCE, folder)
    service.run_summary(FINANCE, folder, claim, traceparent=PARENT)
    stored.flush()
    ((*_, status, attrs),) = rows(db, "trace_spans")
    assert status == "failed" and attrs["intellidocs.status"] == "failed"


@pytest.mark.db
def test_a_recheck_is_stored_and_its_wait_is_derived(db, stored):
    document_id = add_document(db)
    document_jobs.enqueue_recheck(db, document_id, "filed", traceparent=PARENT)
    job = document_jobs.claim_next(db, "w1")
    document_jobs.recheck_job(job, "w1")
    stored.flush()
    (recheck,) = rows(db, "trace_spans")
    (wait,) = rows(db, "trace_row_spans")
    assert recheck[:4] == (TRACE, tracecontext.span_id_of(job.id), SPAN, "recheck")
    assert wait[2] == SPAN and recheck[1] != wait[1]


@pytest.mark.db
def test_spans_that_have_rows_are_not_stored_twice(db, stored):
    with start_run(add_document(db), GRAPH_VERSION, pack="medical") as run:
        run.finish("checks_passed")
    stored.flush()
    assert stored.failed == 0 and rows(db, "trace_spans") == []


def test_a_database_that_is_down_never_fails_the_work():
    def refuse():
        raise OSError("no database")

    exp = export.Exporter([export.DatabaseSink(refuse)])
    now = datetime.now(timezone.utc)
    spans = export.summary_spans(None, pack="medical", start=now, end=now, status="ok")
    exp.submit(export.OrgSpans(spans, "00000000-0000-4000-8000-000000000001"))
    exp.flush()
    assert exp.failed == 1
    exp.close()
