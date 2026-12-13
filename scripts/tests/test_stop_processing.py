"""
Stopping a document's processing without deleting it (document_jobs.stop)
against the test database, with the fake model client: a queued job stops
at once; a running one is ended by its worker at its next write, which
writes nothing more of the document's; a stop after the result changes
nothing; a job whose worker died after the request is never resumed; a
stopped document is processed again as a new run; a re-check is never
stopped. See docs/adr/0006-durable-traceable-runs.md.
"""

import time
from types import SimpleNamespace

import pytest

import document_jobs as jobs
import llm
from test_document_jobs import (
    add_document,
    crashed_run,
    expire_lease,
    insight_row,
    job_row,
    replies_for,
    thread_rows,
)


def stop_requested(db, job_id) -> bool:
    with db.cursor() as cur:
        cur.execute("SELECT stop_requested_at IS NOT NULL FROM jobs WHERE id = %s",
                    (job_id,))  # fmt: skip
        return cur.fetchone()[0]


def run_state(db, run_id):
    with db.cursor() as cur:
        cur.execute(
            "SELECT end_state, ended_at IS NOT NULL FROM pipeline_runs WHERE id = %s",
            (run_id,),
        )
        return cur.fetchone()


def test_a_queued_job_is_stopped_at_once(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)

    assert jobs.stop(db, doc) == "stopped"

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["error"]) == ("stopped", None, None)
    assert insight_row(db, doc) == ("stopped", None, None)
    assert jobs.claim_next(db, "A") is None  # nothing left to take
    assert model_client.calls == []


def test_a_running_job_is_stopped_at_its_next_write_and_writes_nothing_more(
    db, model_client
):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)
    chat = model_client.chat
    said = []

    def chat_and_stop(**kw):
        if len(model_client.calls) == 1:  # during the classify call
            said.append(jobs.stop(db, doc))
        return chat(**kw)

    model_client.chat = chat_and_stop
    jobs.process(job, "A")

    assert said == ["stopping"]
    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["error"]) == ("stopped", None, None)
    assert stop_requested(db, row["id"])
    assert insight_row(db, doc) == ("stopped", None, None)
    assert run_state(db, row["run_id"]) == ("stopped", True)
    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM document_records WHERE document_id = %s", (doc,)
        )
        assert cur.fetchone() == (0,)
        cur.execute(
            "SELECT node, status, error FROM pipeline_steps WHERE run_id = %s",
            (row["run_id"],),
        )
        steps = cur.fetchall()
    # No step after the stop: the classify step that was running is closed
    # as failed, with why, and nothing was parsed.
    assert "parse" not in [s[0] for s in steps]
    assert ("classify", "failed", jobs.STOPPED_MID_STEP) in steps
    assert thread_rows(db, row["run_id"]) == 0


def test_a_stop_cuts_off_the_model_call_in_flight(db, model_client):
    # The stop is asked by another process (only the database knows of it):
    # the job's watcher sees it and the streamed reply stops at its next
    # chunk, long before the model would have finished.
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    seen = SimpleNamespace(sent=0, closed=False)

    def endless_reply(**kw):
        def stream():
            try:
                for _ in range(3000):  # 30 s at most
                    seen.sent += 1
                    if seen.sent == 3:
                        with db.cursor() as cur:
                            cur.execute(
                                "UPDATE jobs SET stop_requested_at = now()"
                                " WHERE id = %s",
                                (job.id,),
                            )
                    time.sleep(0.01)
                    yield SimpleNamespace(
                        message=SimpleNamespace(content="word ", tool_calls=None),
                        done=False,
                    )
            finally:
                seen.closed = True

        return stream()

    model_client.chat = endless_reply
    started = time.monotonic()
    jobs.process(job, "A", stop_poll_s=0.05)

    assert time.monotonic() - started < 10
    assert seen.closed and seen.sent < 3000
    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["error"]) == ("stopped", None, None)
    assert insight_row(db, doc) == ("stopped", None, None)
    assert run_state(db, row["run_id"]) == ("stopped", True)
    assert thread_rows(db, row["run_id"]) == 0
    # The cut-off call is no model failure: it records no call.
    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM pipeline_model_calls WHERE run_id = %s",
            (row["run_id"],),
        )
        assert cur.fetchone() == (0,)


def test_a_stop_after_the_result_committed_changes_nothing(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    replies_for(model_client)
    jobs.process(jobs.claim_next(db, "A"), "A")

    assert jobs.stop(db, doc) == "not_running"

    assert insight_row(db, doc)[0] == "checks_passed"
    row = job_row(db, doc)
    assert row["status"] == "done" and not stop_requested(db, row["id"])


@pytest.mark.parametrize("write", ["complete", "fail"])
def test_the_final_write_refuses_once_a_stop_was_asked(db, write):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    assert jobs.stop(db, doc) == "stopping"

    with pytest.raises(jobs.JobStopped):
        if write == "complete":
            jobs.complete(db, job, "A", {"end_state": "checks_passed"})
        else:
            jobs.fail(db, job, "A", "boom")

    assert job_row(db, doc)["status"] == "running"
    assert insight_row(db, doc)[0] == "processing"
    jobs.end_stopped(db, job, "A")
    assert insight_row(db, doc) == ("stopped", None, None)


def test_a_stopped_job_whose_worker_died_is_ended_by_the_next_claim(db, model_client):
    doc = add_document(db)
    replies_for(model_client)
    job, run = crashed_run(db, doc)
    assert jobs.stop(db, doc) == "stopping"
    expire_lease(db, job.id)

    assert jobs.claim_next(db, "B") is None  # never resumed

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"]) == ("stopped", None)
    assert insight_row(db, doc)[0] == "stopped"
    assert run_state(db, run.id) == ("stopped", True)
    assert thread_rows(db, run.id) == 0


def test_a_stopped_document_is_processed_again_as_a_new_run(db, model_client):
    doc = add_document(db)
    replies_for(model_client)
    job, run = crashed_run(db, doc)
    jobs.stop(db, doc)
    expire_lease(db, job.id)
    jobs.claim_next(db, "B")

    assert jobs.enqueue(db, doc) == "queued"
    replies_for(model_client)
    model_client.replies[llm.PRIMARY_MODEL].pop(0)  # its page is read already
    before = len(model_client.calls)
    jobs.process(jobs.claim_next(db, "A"), "A")

    row = job_row(db, doc)
    assert row["status"] == "done" and row["run_id"] != run.id
    # The page the stopped run had read is reused: only classify and parse
    # went to the model.
    assert len(model_client.calls) - before == 2
    assert insight_row(db, doc)[0] == "checks_passed"
    assert run_state(db, run.id)[0] == "stopped"


def test_a_recheck_is_never_stopped(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    replies_for(model_client)
    jobs.process(jobs.claim_next(db, "A"), "A")
    assert jobs.enqueue_recheck(db, doc, "corrected") == "queued"

    assert jobs.stop(db, doc) == "not_running"

    with db.cursor() as cur:
        cur.execute(
            "SELECT status, stop_requested_at FROM jobs WHERE document_id = %s"
            " AND kind = 'recheck'",
            (doc,),
        )
        assert cur.fetchone() == ("queued", None)


@pytest.mark.parametrize("how", ["unknown", "deleted", "not a uuid"])
def test_a_stop_of_no_shown_document_says_so(db, how):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    if how == "deleted":
        with db.cursor() as cur:
            cur.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (doc,))
    target = {
        "unknown": "00000000-0000-0000-0000-000000000000",
        "deleted": doc,
        "not a uuid": "nope",
    }[how]

    assert jobs.stop(db, target) == "no_such_document"
    assert job_row(db, doc)["status"] == "queued"


def test_the_stop_watcher_sees_the_request_and_the_route_sets_it_at_once(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    # Polled: the request is seen within the interval.
    with jobs.StopWatcher(job, every=0.05) as watcher:
        with db.cursor() as cur:
            cur.execute("UPDATE jobs SET stop_requested_at = now() WHERE id = %s",
                        (job.id,))  # fmt: skip
        assert watcher.event.wait(5)
    with db.cursor() as cur:
        cur.execute("UPDATE jobs SET stop_requested_at = NULL WHERE id = %s",
                    (job.id,))  # fmt: skip
    # The fast path: a stop asked in this process sets the event at once,
    # long before the next poll.
    with jobs.StopWatcher(job, every=3600) as watcher:
        assert jobs.stop(db, doc) == "stopping"
        assert watcher.event.is_set()
    assert jobs.signal_stop(doc) is False  # forgotten once the job ends
