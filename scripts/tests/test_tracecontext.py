"""
W3C trace context in the AI service (observability/tracecontext.py): the
traceparent the Go API sends is parsed, kept on the job, and the job's run
joins that trace. See docs/adr/0006-durable-traceable-runs.md.
"""

import re

import pytest

import document_jobs as jobs
from observability import start_run, tracecontext
from test_document_jobs import add_document

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
SPAN = "00f067aa0ba902b7"
GOOD = f"00-{TRACE}-{SPAN}-01"


def test_a_traceparent_is_parsed_and_formatted():
    parent = tracecontext.parse(GOOD)
    assert parent == tracecontext.Parent(TRACE, SPAN, "01")
    assert parent.header() == GOOD


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        "garbage",
        f"01-{TRACE}-{SPAN}-01",
        f"00-{TRACE.upper()}-{SPAN}-01",
        f"00-{TRACE[:-1]}-{SPAN}-01",
        f"00-{'0' * 32}-{SPAN}-01",
        f"00-{TRACE}-{'0' * 16}-01",
        f"00-{TRACE}-{SPAN}-01-extra",
    ],
)
def test_a_malformed_or_all_zero_traceparent_is_ignored(bad):
    assert tracecontext.parse(bad) is None


def test_a_row_s_span_id_is_derived_from_its_uuid():
    row = "9f1c2b9e-1111-4222-8333-944455556666"
    span = tracecontext.span_id_of(row)
    assert re.fullmatch(r"[0-9a-f]{16}", span)
    assert span == tracecontext.span_id_of(row)
    assert span != tracecontext.span_id_of("9f1c2b9e-1111-4222-8333-944455556667")


@pytest.mark.db
def test_a_job_keeps_its_traceparent_and_its_run_joins_the_trace(db):
    doc = add_document(db)
    assert jobs.enqueue(db, doc, traceparent=GOOD) == "queued"
    job = jobs.claim_next(db, "A")
    assert job.traceparent == GOOD

    with start_run(
        doc, "test", pack="medical", parent=tracecontext.parse(job.traceparent)
    ) as run:
        assert run.trace_id == TRACE
    with db.cursor() as cur:
        cur.execute(
            "SELECT trace_id, parent_span_id FROM pipeline_runs WHERE id = %s",
            (run.id,),
        )
        assert cur.fetchone() == (TRACE, SPAN)


@pytest.mark.db
def test_a_run_with_no_parent_starts_a_new_trace(db):
    doc = add_document(db)
    with start_run(doc, "test", pack="medical") as first:
        pass
    with start_run(doc, "test", pack="medical") as second:
        pass
    assert first.trace_id != second.trace_id
    assert re.fullmatch(r"[0-9a-f]{32}", first.trace_id)
    with db.cursor() as cur:
        cur.execute(
            "SELECT parent_span_id FROM pipeline_runs WHERE id = %s", (first.id,)
        )
        assert cur.fetchone() == (None,)


@pytest.mark.db
def test_the_database_refuses_a_malformed_traceparent(db):
    import psycopg

    doc = add_document(db)
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        with db.cursor() as cur:
            cur.execute(
                "INSERT INTO jobs (document_id, traceparent) VALUES (%s, %s)",
                (doc, "not-a-traceparent"),
            )
