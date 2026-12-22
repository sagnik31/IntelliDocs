"""
Document jobs (document_jobs) against the test database, with the fake
model client: queueing, claiming with a lease, takeover and parking, every
write conditional on the claim, a job run through the graph, a crashed
worker's run resumed from its checkpoint by another, and the worker thread.
"""

import json
import threading
import time
import types
import uuid

import pytest

import document_jobs as jobs
import llm
from dataset.build import DATASET_DIR
from dataset_records import DOCS, expected_patient, key, parse_of
import domains
from document_jobs import LostClaim
from observability import context, resume_run, start_run
from pipeline import checkpoints
from pipeline import graph as document_graph
from test_service_logging import line_with

PRIMARY, FALLBACK = llm.PRIMARY_MODEL, llm.FALLBACK_MODEL
PATIENT = domains.get("medical").filing


# -------------------------------------------------------------------
# Rows
# -------------------------------------------------------------------
def add_document(db, doc_id: str = "d02") -> str:
    """
    A dataset document, uploaded by a reviewer "for" its patient's folder,
    which holds the manifest's details (as dataset.load makes it).
    """
    patient = expected_patient(doc_id)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO organizations (name) VALUES ('Test Hospital')"
            " ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id"
        )
        (org,) = cur.fetchone()
        cur.execute(
            "INSERT INTO staff_users (org_id, email, full_name) VALUES (%s, %s, %s)"
            " RETURNING id",
            (org, f"{doc_id}-{time.monotonic_ns()}@hospital.test", "Dr Test"),
        )
        (user,) = cur.fetchone()
        cur.execute(
            "SELECT id FROM folders WHERE org_id = %s AND domain = 'medical'"
            " AND mrn = %s AND deleted_at IS NULL",
            (org, patient.mrn),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO folders (org_id, kind, domain, name, mrn, date_of_birth,"
                " sex) VALUES (%s, 'entity', 'medical', %s, %s, %s, %s) RETURNING id",
                (org, patient.name, patient.mrn, patient.date_of_birth, patient.sex),
            )
            row = cur.fetchone()
            cur.execute(
                "INSERT INTO folder_names (folder_id, org_id, domain, key, name)"
                " VALUES (%s, %s, 'medical', %s, %s)",
                (row[0], org, PATIENT.match_key(patient.name), patient.name),
            )
        cur.execute(
            "INSERT INTO documents (org_id, hint_folder_id, uploaded_by,"
            " original_name, content_type, storage_path)"
            " VALUES (%s, %s, %s, 'a', 'image/png', %s) RETURNING id",
            (org, row[0], user, str(DATASET_DIR / DOCS[doc_id]["file"])),
        )
        return str(cur.fetchone()[0])


def job_row(db, document_id) -> dict | None:
    with db.cursor() as cur:
        cur.execute(
            "SELECT id::text, status, attempts, claimed_by, run_id::text, error"
            " FROM jobs WHERE document_id = %s ORDER BY created_at DESC LIMIT 1",
            (document_id,),
        )
        row = cur.fetchone()
        return dict(zip([c.name for c in cur.description], row)) if row else None


def insight_row(db, document_id):
    with db.cursor() as cur:
        cur.execute(
            "SELECT status, html_insights, error_message FROM insights"
            " WHERE document_id = %s",
            (document_id,),
        )
        return cur.fetchone()


def set_insight(db, document_id, status, error=None):
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO insights (document_id, status, error_message)"
            " VALUES (%s, %s, %s) ON CONFLICT (document_id) DO UPDATE"
            " SET status = EXCLUDED.status, error_message = EXCLUDED.error_message",
            (document_id, status, error),
        )


def expire_lease(db, job_id):
    with db.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET lease_until = now() - interval '1 second' WHERE id = %s",
            (job_id,),
        )


def replies_for(model_client, doc_id: str = "d02"):
    model_client.replies[PRIMARY] = [
        *["\n".join(p.lines) for p in key(doc_id).pages],
        json.dumps({"document_type": DOCS[doc_id]["type"]}),
        parse_of(key(doc_id)).model_dump_json(),
    ]


# -------------------------------------------------------------------
# Queue
# -------------------------------------------------------------------
def test_a_new_document_is_queued_and_shows_processing(db):
    doc = add_document(db)

    assert jobs.enqueue(db, doc) == "queued"

    assert job_row(db, doc)["status"] == "queued"
    assert insight_row(db, doc) == ("processing", None, None)


def test_a_document_with_an_open_job_is_not_queued_twice(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)

    assert jobs.enqueue(db, doc) == "already_queued"
    assert jobs.enqueue(db, doc, reprocess=True) == "already_queued"


@pytest.mark.parametrize("status", ["checks_passed", "verified", "needs_review"])
def test_a_finished_document_is_left_alone_unless_reprocessed(db, status):
    doc = add_document(db)
    set_insight(db, doc, status)

    assert jobs.enqueue(db, doc) == "already_done"
    assert job_row(db, doc) is None
    assert jobs.enqueue(db, doc, reprocess=True) == "queued"
    assert insight_row(db, doc)[0] == "processing"


def test_a_failed_document_is_queued_again_with_its_error_cleared(db):
    doc = add_document(db)
    set_insight(db, doc, "failed", error="earlier error")

    assert jobs.enqueue(db, doc) == "queued"
    assert insight_row(db, doc) == ("processing", None, None)


@pytest.mark.parametrize("doc", ["00000000-0000-0000-0000-000000000000", "not-a-uuid"])
def test_an_unknown_document_is_not_queued(db, doc):
    assert jobs.enqueue(db, doc) == "no_such_document"


@pytest.mark.parametrize("reprocess", [False, True])
def test_a_deleted_document_is_not_queued(db, reprocess):
    # Deleted after the API checked it, before the service queued it.
    doc = add_document(db)
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (doc,))

    assert jobs.enqueue(db, doc, reprocess=reprocess) == "no_such_document"
    assert job_row(db, doc) is None


# -------------------------------------------------------------------
# Claims
# -------------------------------------------------------------------
def test_the_oldest_job_is_claimed_for_a_lease(db):
    first, second = add_document(db), add_document(db)
    jobs.enqueue(db, first)
    jobs.enqueue(db, second)

    job = jobs.claim_next(db, "A")

    assert (job.document_id, job.attempts, job.run_id) == (first, 1, None)
    row = job_row(db, first)
    assert (row["status"], row["claimed_by"], row["attempts"]) == ("running", "A", 1)
    assert jobs.claim_next(db, "B").document_id == second
    assert jobs.claim_next(db, "C") is None


def test_a_job_whose_lease_ran_out_is_taken_over(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    assert jobs.claim_next(db, "B") is None  # A's lease still holds

    expire_lease(db, job.id)
    taken = jobs.claim_next(db, "B")

    assert (taken.id, taken.attempts) == (job.id, 2)
    assert job_row(db, doc)["claimed_by"] == "B"


def test_a_job_claimed_too_often_is_parked(db, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_ATTEMPTS", 2)
    doc = add_document(db)
    jobs.enqueue(db, doc)
    for worker in ("A", "B"):
        job = jobs.claim_next(db, worker)
        expire_lease(db, job.id)

    assert jobs.claim_next(db, "C") is None

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["attempts"]) == ("parked", None, 3)
    message = jobs.PARKED.format(n=2)
    assert row["error"] == message
    assert insight_row(db, doc) == ("failed", None, message)
    assert jobs.enqueue(db, doc) == "queued"  # it can be requested again


def test_a_parked_job_s_run_is_ended(db, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_ATTEMPTS", 1)
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    run = start_run(doc, "test", pack="medical")
    run.close()  # the worker died with its run open
    jobs.set_run(db, job, "A", run.id)
    expire_lease(db, job.id)

    jobs.claim_next(db, "B")

    with db.cursor() as cur:
        cur.execute(
            "SELECT end_state, error FROM pipeline_runs WHERE id = %s", (run.id,)
        )
        assert cur.fetchone() == ("failed", jobs.PARKED.format(n=1))


@pytest.mark.parametrize(
    "write",
    [
        lambda db, job, w: jobs.renew_lease(db, job, w),
        lambda db, job, w: jobs.set_run(db, job, w, None),
        lambda db, job, w: jobs.complete(db, job, w, {"end_state": "checks_passed"}),
        lambda db, job, w: jobs.fail(db, job, w, "late error"),
    ],
    ids=["renew", "set-run", "complete", "fail"],
)
def test_a_worker_that_lost_its_claim_writes_nothing(db, write):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    expire_lease(db, job.id)
    jobs.claim_next(db, "B")

    with pytest.raises(LostClaim):
        write(db, job, "A")

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["error"]) == ("running", "B", None)
    assert insight_row(db, doc) == ("processing", None, None)


@pytest.mark.parametrize(
    "write",
    [
        lambda db, job, w: jobs.renew_lease(db, job, w),
        lambda db, job, w: jobs.set_run(db, job, w, None),
        lambda db, job, w: jobs.complete(db, job, w, {"end_state": "checks_passed"}),
        lambda db, job, w: jobs.fail(db, job, w, "late error"),
    ],
    ids=["renew", "set-run", "complete", "fail"],
)
def test_a_lease_that_ran_out_untaken_is_not_held(db, write):
    # No other worker has taken the job yet, but it may at any moment.
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    expire_lease(db, job.id)

    with pytest.raises(LostClaim):
        write(db, job, "A")

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"], row["error"]) == ("running", "A", None)
    assert insight_row(db, doc) == ("processing", None, None)


def _no_beat():
    """A heartbeat that never noticed anything: the claim is checked in SQL."""
    return types.SimpleNamespace(lost=threading.Event())


def step_row(db, run_id, node) -> tuple:
    with db.cursor() as cur:
        cur.execute(
            "SELECT status, output FROM pipeline_steps WHERE run_id = %s AND node = %s",
            (run_id, node),
        )
        return cur.fetchone()


@pytest.mark.parametrize("how", ["taken_over", "lease_ran_out", "deleted"])
def test_a_step_ending_after_the_claim_is_gone_writes_nothing(db, how):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    claim = jobs.JobClaim(job, "A", _no_beat())
    run = start_run(doc, document_graph.GRAPH_VERSION, claim=claim, pack="medical")
    jobs.set_run(db, job, "A", run.id)
    with pytest.raises(LostClaim), run.step("parse") as step:
        # The model call is under way when the claim goes.
        expire_lease(db, job.id)
        if how == "taken_over":
            jobs.claim_next(db, "B")
        elif how == "lease_ran_out":
            pass
        else:
            with db.cursor() as cur:
                cur.execute(
                    "UPDATE jobs SET lease_until = now() + interval '5 minutes'"
                    " WHERE id = %s",
                    (job.id,),
                )
                cur.execute(
                    "UPDATE documents SET deleted_at = now() WHERE id = %s", (doc,)
                )
        step.output = {"parsed": "late"}
    assert step_row(db, run.id, "parse") == ("running", None)
    run.close()


def test_an_old_worker_reopening_a_taken_over_run_changes_nothing(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    a = jobs.claim_next(db, "A")
    run = start_run(doc, document_graph.GRAPH_VERSION, pack="medical")
    jobs.set_run(db, a, "A", run.id)
    run.close()  # A pauses
    expire_lease(db, a.id)
    b = jobs.claim_next(db, "B")
    new = resume_run(run.id, claim=jobs.JobClaim(b, "B", _no_beat()))
    under_way = new.step("transcribe")  # B's step, under way
    under_way.__enter__()

    with pytest.raises(LostClaim):
        resume_run(run.id, claim=jobs.JobClaim(a, "A", _no_beat()))

    assert step_row(db, run.id, "transcribe") == ("running", None)
    under_way.__exit__(None, None, None)
    new.close()


def test_the_heartbeat_renews_the_lease_and_notices_a_lost_claim(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    with db.cursor() as cur:  # about to run out: only renewals keep it
        cur.execute(
            "UPDATE jobs SET lease_until = now() + interval '0.2 second' WHERE id = %s",
            (job.id,),
        )

    with jobs.Heartbeat(job, "A", every=0.05) as beat:
        time.sleep(0.3)
        assert jobs.claim_next(db, "B") is None  # renewed: still A's
        assert not beat.lost.is_set()
        expire_lease(db, job.id)
        while jobs.claim_next(db, "B") is None:  # a renewal may land first
            expire_lease(db, job.id)
        for _ in range(50):
            if beat.lost.is_set():
                break
            time.sleep(0.05)

    assert beat.lost.is_set()


def test_a_lease_that_runs_out_unrenewed_counts_as_lost(db, monkeypatch):
    # The database can't be reached, so the lease isn't renewed: once it
    # has run out another worker may hold the job, so this one stops.
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    calls = []

    def renew(conn, job, worker):
        calls.append(worker)
        if len(calls) == 1:
            return 0.2  # the first renewal, on entering: 0.2 s left
        raise OSError("database unreachable")

    monkeypatch.setattr(jobs, "renew_lease", renew)
    with jobs.Heartbeat(job, "A", every=0.05) as beat:
        for _ in range(100):
            if beat.lost.is_set():
                break
            time.sleep(0.02)

    assert beat.lost.is_set() and len(calls) > 1


def run_row(db, run_id) -> tuple:
    with db.cursor() as cur:
        cur.execute(
            "SELECT end_state, ended_at IS NULL FROM pipeline_runs WHERE id = %s",
            (run_id,),
        )
        return cur.fetchone()


def test_a_worker_that_loses_its_job_mid_run_stops_and_leaves_the_run_to_the_new_owner(
    db, model_client
):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)
    taken = []
    chat = model_client.chat

    def chat_and_lose_the_job(**kw):
        # While A's classify call runs, its lease runs out and B takes over.
        if len(model_client.calls) == 1:
            expire_lease(db, job.id)
            taken.append(jobs.claim_next(db, "B"))
        return chat(**kw)

    model_client.chat = chat_and_lose_the_job
    jobs.process(job, "A")

    [b] = taken
    run_id = b.run_id
    # A wrote nothing more: no record, the run still open for B, and the
    # checkpoints B resumes from still there.
    assert job_row(db, doc)["claimed_by"] == "B"
    assert insight_row(db, doc) == ("processing", None, None)
    assert run_row(db, run_id) == (None, True)
    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM document_records WHERE document_id = %s", (doc,)
        )
        assert cur.fetchone() == (0,)
        cur.execute("SELECT node FROM pipeline_steps WHERE run_id = %s", (run_id,))
        assert "parse" not in [r[0] for r in cur.fetchall()]
    assert thread_rows(db, run_id) > 0

    # The step that finished after the takeover is not checkpointed: B does it.
    model_client.chat = chat
    replies_for(model_client)
    model_client.replies[PRIMARY] = model_client.replies[PRIMARY][-2:]
    jobs.process(b, "B")

    assert insight_row(db, doc)[0] == "checks_passed"
    assert run_row(db, run_id) == ("checks_passed", False)


def test_a_record_save_or_run_end_without_the_claim_is_refused(db):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    run = start_run(doc, document_graph.GRAPH_VERSION, pack="medical")
    jobs.set_run(db, job, "A", run.id)
    with jobs.Heartbeat(job, "A") as beat:
        run.claim = jobs.JobClaim(job, "A", beat)
        expire_lease(db, job.id)
        jobs.claim_next(db, "B")

        with pytest.raises(LostClaim):
            run.finish("checks_passed")
        with pytest.raises(LostClaim), run.step("open"):
            pass
    assert beat.lost.is_set()
    assert run_row(db, run.id) == (None, True)
    run.close()


# -------------------------------------------------------------------
# Running a job
# -------------------------------------------------------------------
def test_a_job_runs_the_document_through_the_graph(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)

    jobs.process(job, "A")

    status, html, error = insight_row(db, doc)
    assert (status, error) == ("checks_passed", None)
    assert "<h1>Prescription</h1>" in html
    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"]) == ("done", None)
    with db.cursor() as cur:
        cur.execute(
            "SELECT end_state FROM pipeline_runs WHERE id = %s", (row["run_id"],)
        )
        assert cur.fetchone() == ("checks_passed",)
        cur.execute("SELECT extracted_markdown FROM documents WHERE id = %s", (doc,))
        assert cur.fetchone()[0] == "\n".join(key("d02").pages[0].lines)
        cur.execute("SELECT run_id::text FROM document_records WHERE document_id = %s",
                    (doc,))  # fmt: skip
        assert cur.fetchone() == (row["run_id"],)


def test_a_job_that_fails_stores_the_error_on_the_job_and_the_document(
    db, model_client
):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    model_client.replies[PRIMARY] = [ConnectionError("down")]
    model_client.replies[FALLBACK] = [ConnectionError("down")]

    jobs.process(job, "A")

    row = job_row(db, doc)
    assert row["status"] == "failed" and "No model could be reached" in row["error"]
    status, _, error = insight_row(db, doc)
    assert status == "failed" and error == row["error"]
    with db.cursor() as cur:
        cur.execute(
            "SELECT end_state FROM pipeline_runs WHERE id = %s", (row["run_id"],)
        )
        assert cur.fetchone() == ("failed",)


def test_a_deleted_document_s_job_is_gone_with_it(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    with db.cursor() as cur:
        cur.execute("DELETE FROM documents WHERE id = %s", (doc,))

    jobs.process(job, "A")  # nothing to write to; nothing raised

    assert job_row(db, doc) is None
    assert model_client.calls == []


def test_a_soft_deleted_document_is_not_processed(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET deleted_at = NOW() WHERE id = %s", (doc,))

    jobs.process(job, "A")

    assert model_client.calls == []
    row = job_row(db, doc)
    assert row["status"] == "failed" and row["error"] == "the document was deleted"


def test_a_job_whose_document_is_deleted_mid_run_stops_without_writing(
    db, model_client
):
    # docs/adr/0015-patient-records-on-the-desktop.md: every write checks
    # that the document is still shown, not only the job's start.
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)
    chat = model_client.chat

    def chat_and_delete(**kw):
        if len(model_client.calls) == 1:  # during the classify call
            with db.cursor() as cur:
                cur.execute(
                    "UPDATE documents SET deleted_at = now() WHERE id = %s", (doc,)
                )
        return chat(**kw)

    model_client.chat = chat_and_delete
    jobs.process(job, "A")

    row = job_row(db, doc)
    assert (row["status"], row["claimed_by"]) == ("failed", None)
    assert row["error"] == jobs.DELETED_MID_RUN
    # Nothing of the document's was written after the delete: no result,
    # no record, no later step, and no checkpoint left holding its content.
    assert insight_row(db, doc) == ("processing", None, None)
    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM document_records WHERE document_id = %s", (doc,)
        )
        assert cur.fetchone() == (0,)
        cur.execute(
            "SELECT node FROM pipeline_steps WHERE run_id = %s", (row["run_id"],)
        )
        assert "parse" not in [r[0] for r in cur.fetchall()]
    assert thread_rows(db, row["run_id"]) == 0


def test_the_expected_patient_is_the_hinted_folders_details(db):
    doc = add_document(db, "d02")
    state = jobs.document_state(db, doc)
    # Everything the patient-match check compares, not just a name.
    assert state["expected_patient"] == expected_patient("d02")
    assert state["uploaded_by"] == "Dr Test"
    # A patient's documents are not compared with each other.
    assert "case_peers" not in state


def test_a_crashed_worker_s_run_is_resumed_by_the_next_and_its_late_write_refused(
    db, model_client
):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)

    # Worker A transcribes the page, then dies before classifying: its run
    # is left open, with the graph's state checkpointed under the run's id.
    run = start_run(doc, document_graph.GRAPH_VERSION, pack="medical")
    jobs.set_run(db, job, "A", run.id)
    with checkpoints.open_checkpointer() as saver:
        graph = document_graph.build(checkpointer=saver, interrupt_before=["classify"])
        token = context.current_run.set(run)
        try:
            graph.invoke(
                jobs.document_state(db, doc),
                {"configurable": {"thread_id": run.id}, "recursion_limit": 100},
            )
        finally:
            context.current_run.reset(token)
            run.close()
    expire_lease(db, job.id)

    taken = jobs.claim_next(db, "B")
    assert (taken.run_id, taken.attempts) == (run.id, 2)
    jobs.process(taken, "B")

    assert insight_row(db, doc)[0] == "checks_passed"
    with db.cursor() as cur:
        cur.execute(
            "SELECT node FROM pipeline_steps WHERE run_id = %s ORDER BY seq", (run.id,)
        )
        assert [r[0] for r in cur.fetchall()] == [
            "open", "transcribe", "route", "classify", "parse", "validate", "render",
            "finish",
        ]  # fmt: skip
        cur.execute("SELECT end_state FROM pipeline_runs WHERE id = %s", (run.id,))
        assert cur.fetchone() == ("checks_passed",)
    # The page was transcribed once: B went on from A's checkpoint.
    vision_calls = [c for c in model_client.calls if c["messages"][-1].get("images")]
    assert len(vision_calls) == 1
    with pytest.raises(LostClaim):
        jobs.fail(db, job, "A", "A's late error")
    assert insight_row(db, doc)[0] == "checks_passed"


# -------------------------------------------------------------------
# The worker thread
# -------------------------------------------------------------------
def test_the_worker_takes_queued_jobs_until_stopped(db, model_client):
    doc = add_document(db)
    replies_for(model_client)
    worker = jobs.Worker(poll_s=0.05)
    worker.start()
    try:
        jobs.enqueue(db, doc)
        worker.wake.set()
        for _ in range(200):
            if insight_row(db, doc)[0] != "processing":
                break
            time.sleep(0.05)
    finally:
        worker.stop(timeout=10)

    assert insight_row(db, doc)[0] == "checks_passed"
    assert job_row(db, doc)["status"] == "done"


def test_a_reprocess_is_a_new_run_whose_record_replaces_the_last(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    replies_for(model_client)
    jobs.process(jobs.claim_next(db, "A"), "A")
    first = job_row(db, doc)["run_id"]

    assert jobs.enqueue(db, doc, reprocess=True) == "queued"
    replies_for(model_client)
    jobs.process(jobs.claim_next(db, "A"), "A")

    second = job_row(db, doc)["run_id"]
    assert second != first
    assert insight_row(db, doc)[0] == "checks_passed"
    with db.cursor() as cur:
        cur.execute("SELECT run_id::text FROM document_records WHERE document_id = %s",
                    (doc,))  # fmt: skip
        assert cur.fetchone() == (second,)
        cur.execute("SELECT count(*) FROM pipeline_runs WHERE document_id = %s", (doc,))
        assert cur.fetchone() == (2,)


# -------------------------------------------------------------------
# Checkpoints go when the run ends or its document goes
# -------------------------------------------------------------------
CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")


def thread_rows(db, run_id: str) -> int:
    with db.cursor() as cur:
        return sum(
            cur.execute(
                f"SELECT count(*) FROM langgraph.{t} WHERE thread_id = %s", (run_id,)
            ).fetchone()[0]
            for t in CHECKPOINT_TABLES
        )


def crashed_run(db, doc: str):
    """A job's run left open after its first page, with its checkpoints."""
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    run = start_run(doc, document_graph.GRAPH_VERSION, pack="medical")
    jobs.set_run(db, job, "A", run.id)
    with checkpoints.open_checkpointer() as saver:
        graph = document_graph.build(checkpointer=saver, interrupt_before=["classify"])
        token = context.current_run.set(run)
        try:
            graph.invoke(
                jobs.document_state(db, doc),
                {"configurable": {"thread_id": run.id}, "recursion_limit": 100},
            )
        finally:
            context.current_run.reset(token)
            run.close()
    assert thread_rows(db, run.id) > 0
    return job, run


def rows_naming(db, needles: list[str]) -> list[str]:
    """Every table, in every schema, with a row that holds one of `needles`."""
    with db.cursor() as cur:
        cur.execute(
            "SELECT table_schema, table_name FROM information_schema.tables"
            " WHERE table_type = 'BASE TABLE'"
            " AND table_schema NOT IN ('pg_catalog', 'information_schema')"
        )
        tables = cur.fetchall()
        found = []
        for schema, table in tables:
            cur.execute(
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_schema = %s AND table_name = %s AND data_type = 'bytea'",
                (schema, table),
            )
            blobs = [c for (c,) in cur.fetchall()]
            for needle in needles:
                tests = ["t::text LIKE %s"] + [
                    f"position(convert_to(%s, 'UTF8') in t.\"{c}\") > 0" for c in blobs
                ]
                params = [f"%{needle}%"] + [needle] * len(blobs)
                cur.execute(
                    f'SELECT 1 FROM "{schema}"."{table}" t WHERE {" OR ".join(tests)}'
                    " LIMIT 1",
                    params,
                )
                if cur.fetchone():
                    found.append(f"{schema}.{table}")
        return sorted(set(found))


def test_a_finished_job_leaves_no_checkpoints(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)

    jobs.process(job, "A")

    assert insight_row(db, doc)[0] == "checks_passed"
    assert thread_rows(db, job_row(db, doc)["run_id"]) == 0


def test_a_failed_job_leaves_no_checkpoints(db, model_client):
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    model_client.replies[PRIMARY] = [ConnectionError("down")]
    model_client.replies[FALLBACK] = [ConnectionError("down")]

    jobs.process(job, "A")

    row = job_row(db, doc)
    assert row["status"] == "failed"
    assert thread_rows(db, row["run_id"]) == 0


def test_ending_an_open_run_deletes_its_checkpoints(db, model_client):
    replies_for(model_client)
    _, run = crashed_run(db, add_document(db))

    with resume_run(run.id) as again:
        again.finish("failed", error="stopped")

    assert thread_rows(db, run.id) == 0


def test_deleting_a_document_leaves_no_row_that_names_it(db, model_client):
    replies_for(model_client)
    doc = add_document(db)
    _, run = crashed_run(db, doc)
    keep = add_document(db)  # another patient's document stays
    jobs.enqueue(db, keep)
    before = rows_naming(db, [doc, run.id])
    assert {"public.documents", "public.pipeline_steps", "langgraph.checkpoints",
            "langgraph.checkpoint_blobs"} <= set(before)  # fmt: skip

    with db.cursor() as cur:
        cur.execute("DELETE FROM documents WHERE id = %s", (doc,))

    # The audit trail is append-only and keeps the document's id, as an id
    # only (docs/adr/0008-patient-data-protection.md): its routing row.
    assert rows_naming(db, [doc, run.id]) in ([], ["public.audit_events"])
    with db.cursor() as cur:
        cur.execute(
            "SELECT action, details::text FROM audit_events WHERE target_id = %s",
            (str(doc),),
        )
        for action, details in cur.fetchall():
            assert action == "document_routed"
            assert "Test" not in details and "/" not in details
    assert rows_naming(db, [keep]) != []


def test_a_checkpoint_that_cant_be_deleted_is_logged_not_raised(json_log):
    class Saver:
        def delete_thread(self, run_id):
            raise RuntimeError("gone")

    jobs._delete_thread(Saver(), "r1")

    line = line_with(json_log, "checkpoints_not_deleted")
    assert line["run_id"] == "r1"


# -------------------------------------------------------------------
# Audit samples
# -------------------------------------------------------------------
def test_the_audit_pick_is_fixed_by_the_run_and_takes_about_the_rate():
    runs = [str(uuid.uuid5(uuid.NAMESPACE_URL, f"run-{i}")) for i in range(5000)]
    picked = [r for r in runs if jobs.audit_sampled(r, 0.10)]
    assert 0.08 < len(picked) / len(runs) < 0.12
    assert picked == [r for r in runs if jobs.audit_sampled(r, 0.10)]
    assert not any(jobs.audit_sampled(r, 0.0) for r in runs[:100])
    assert all(jobs.audit_sampled(r, 1.0) for r in runs[:100])


@pytest.mark.parametrize("raw", ["-0.1", "1.5", "ten"])
def test_a_sample_rate_outside_0_to_1_is_refused(raw):
    with pytest.raises(ValueError):
        jobs._sample_rate(raw)


def audit_samples_of(db, document_id):
    with db.cursor() as cur:
        cur.execute(
            "SELECT run_id::text, completed_at FROM audit_samples"
            " WHERE document_id = %s",
            (document_id,),
        )
        return cur.fetchall()


@pytest.mark.parametrize("rate, sampled", [(1.0, True), (0.0, False)])
def test_a_run_that_passed_its_checks_picked_for_audit_is_stored_with_it(
    db, model_client, monkeypatch, json_log, rate, sampled
):
    monkeypatch.setattr(jobs, "AUDIT_SAMPLE_RATE", rate)
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    replies_for(model_client)

    jobs.process(job, "A")

    assert insight_row(db, doc)[0] == "checks_passed"
    run_id = job_row(db, doc)["run_id"]
    assert audit_samples_of(db, doc) == ([(run_id, None)] if sampled else [])
    assert line_with(json_log, "job_completed")["audit_sampled"] is sampled


def test_pages_without_review_operations_are_never_sampled(db, monkeypatch):
    monkeypatch.setattr(jobs, "AUDIT_SAMPLE_RATE", 1.0)
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    with start_run(doc, "test", pack="other") as run:
        run.finish("checks_passed")
    final = {"end_state": "checks_passed", "domain": "other"}
    assert not jobs.complete(db, job, "A", final, run_id=run.id)
    assert audit_samples_of(db, doc) == []


def test_a_run_that_needs_review_is_never_sampled(db, monkeypatch):
    monkeypatch.setattr(jobs, "AUDIT_SAMPLE_RATE", 1.0)
    doc = add_document(db)
    jobs.enqueue(db, doc)
    job = jobs.claim_next(db, "A")
    with start_run(doc, "test", pack="medical") as run:
        run.finish("needs_review")

    assert not jobs.complete(db, job, "A", {"end_state": "needs_review"},
                             run_id=run.id)  # fmt: skip
    assert audit_samples_of(db, doc) == []


def test_no_run_ends_verified():
    # Only a reviewer's sign-off makes a document verified, until an
    # unsafe-error rate under 1% is shown on real documents.
    # See docs/adr/0013-model-choice-after-the-first-live-evals.md.
    from observability import tracing
    from pipeline.state import EndState

    assert "verified" not in tracing.END_STATES
    assert "verified" not in EndState.__args__
    assert "checks_passed" in jobs.END_STATES and "verified" in jobs.END_STATES
