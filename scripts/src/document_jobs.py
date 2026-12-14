"""
Document jobs: a queue in Postgres (the jobs table), worked by one worker
thread per AI service process, one document at a time.

- enqueue() adds a job for a document unless one is open, or (unless it is
  a reprocess) the document already reached an end state. The document's
  insights row shows processing from then on.
- claim_next() takes the oldest open job whose lease is free: queued, or
  running under a lease that ran out (its worker died). FOR UPDATE SKIP
  LOCKED keeps two workers off the same job. A job claimed more than
  MAX_ATTEMPTS times is parked instead and its document marked failed,
  so a document that kills its worker can't loop.
- process() runs the claimed job's document through the graph inside a
  pipeline run, with the graph's state checkpointed under the run's id. A
  job taken over from a dead worker resumes that run from its last
  checkpoint. While it runs, a heartbeat thread renews the lease.
- Every write for a job (lease, run id, result, failure) is conditional on
  the worker still holding the claim; a worker that lost it gets
  LostClaim and writes nothing more. So is every write of its run (a step
  started, the record saved, the run ended): the run carries a JobClaim
  checked in each of those transactions, and a worker whose lease ran out
  without a renewal (the database unreachable) counts its claim as lost.
  A worker that lost its claim leaves the run and its checkpoints alone:
  they now belong to the worker that took the job over.
- Each of those writes also checks that the job's document is still shown,
  locking it so a delete waits for the write: a document deleted (or its
  folder deleted) mid-run gets DocumentDeleted, and the job ends without
  writing anything of the document's (no step, record, result or failure).
  See docs/adr/0015-patient-records-on-the-desktop.md.
- stop() stops a document's processing without deleting it. A queued job
  ends at once; a running one gets stop_requested_at, which the same checks
  see: JobStopped, and the worker ends its job, run and insight as stopped
  in one transaction, writing nothing more of the document's. A stop
  watcher reads the request every STOP_POLL_S and sets an event, which
  llm.py reads to cut off the model call in flight. See
  docs/adr/0006-durable-traceable-runs.md.
- A run that ends checks_passed is picked for an optional audit at
  INTELLIDOCS_AUDIT_SAMPLE_RATE (default 0.10), in the same transaction as its
  result: see audit_sampled. No run ends verified
  (docs/adr/0013-model-choice-after-the-first-live-evals.md): a
  checks_passed document is done, labelled as read by no person, and only a
  reviewer's sign-off or a finished audit verifies it
  (docs/adr/0011-clinician-review.md).

Log lines carry ids, counts and statuses only; error messages go to the
database (jobs.error, insights.error_message), never the log.
"""

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

import psycopg
from psycopg.types.json import Jsonb

import domains
import llm
from observability import ClaimLost, resume_run, start_run
from observability import export, tracecontext
from observability.redact import redact
from pipeline import checkpoints, filing, nodes, recheck, route
from pipeline import graph as document_graph
from pipeline.nodes import plain_text
from pipeline.state import initial_state

logger = logging.getLogger("intellidocs.jobs")

LEASE = os.environ.get("INTELLIDOCS_JOB_LEASE", "5 minutes")
HEARTBEAT_S = float(os.environ.get("INTELLIDOCS_JOB_HEARTBEAT_S", "60"))
MAX_ATTEMPTS = int(os.environ.get("INTELLIDOCS_JOB_MAX_ATTEMPTS", "3"))
# How often a running job's stop watcher reads whether a person asked to
# stop it: one indexed row.
STOP_POLL_S = float(os.environ.get("INTELLIDOCS_JOB_STOP_POLL_S", "2"))
POLL_S = 5.0
# How often, at most, a worker with no job does its idle work.
IDLE_S = 60.0


def _sample_rate(raw: str) -> float:
    rate = float(raw)
    if not 0.0 <= rate <= 1.0:
        raise ValueError(
            f"INTELLIDOCS_AUDIT_SAMPLE_RATE must be between 0 and 1, not {raw}"
        )
    return rate


# The share of checks_passed documents that go back to a reviewer as an
# audit: every value checked before the sign-off.
AUDIT_SAMPLE_RATE = _sample_rate(
    os.environ.get("INTELLIDOCS_AUDIT_SAMPLE_RATE", "0.10")
)

# Insight statuses a document stays in until it is reprocessed: the
# run's end states, and verified (a reviewer signed it off).
END_STATES = ("checks_passed", "verified", "needs_review")
PARKED = "stopped after {n} attempts: the worker died each time"


class LostClaim(ClaimLost):
    """This worker no longer holds the job's claim."""


class DocumentDeleted(LostClaim):
    """
    The job's document was deleted (or its folder was) while it ran: the
    job ends and writes nothing more of the document's.
    """


class JobStopped(LostClaim):
    """
    A person asked to stop the job while it ran. This worker still holds the
    claim: it ends the job, its run and the document's insight as stopped
    (end_stopped) and writes nothing more of the document's.
    See docs/adr/0006-durable-traceable-runs.md.
    """


# Why a step still running when its run was stopped was closed.
STOPPED_MID_STEP = "the run was stopped"


# Raises DocumentDeleted unless the document is still shown, locking its
# row until the transaction ends so a delete waits for the write.
_SHOWN = "SELECT deleted_at IS NULL FROM documents WHERE id = %s FOR SHARE"


def _check_shown(cur, document_id: str) -> None:
    cur.execute(_SHOWN, (document_id,))
    row = cur.fetchone()
    if row is None or not row[0]:
        raise DocumentDeleted(f"document {document_id} was deleted")


@dataclass(frozen=True)
class Job:
    id: str
    document_id: str
    attempts: int
    run_id: str | None
    # The traceparent of the API request that queued it (observability/
    # tracecontext.py); its run joins that trace.
    traceparent: str | None = None
    org_id: str | None = None  # the document's organisation
    # process (a run of the graph) or recheck (pipeline/recheck.py), and a
    # re-check's reason.
    kind: str = "process"
    reason: str | None = None


def _obs(event: str, **fields) -> dict:
    return {"obs": {"event": event, **fields}}


def connect() -> psycopg.Connection:
    """DATABASE_URL, as the Go backend; autocommit, with explicit transactions."""
    return psycopg.connect(checkpoints.database_url(), autocommit=True)


def worker_id() -> str:
    """This worker's name in jobs.claimed_by: host, process and a random part."""
    return (
        f"{os.environ.get('COMPUTERNAME', 'host')}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    )


# -------------------------------------------------------------------
# Queue
# -------------------------------------------------------------------
def enqueue(
    conn, document_id: str, *, reprocess: bool = False, traceparent: str | None = None
) -> str:
    """
    Queue a job for the document. Returns what happened: "queued",
    "already_queued", "already_done" (an end state and not a reprocess),
    or "no_such_document" (none, or deleted). The
    document's row is locked while it is checked and the job inserted, so
    a delete in between waits: a deleted document never gets a job.
    `traceparent`, the request's (already checked), is kept on the job.
    See docs/adr/0015-patient-records-on-the-desktop.md.
    """
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "SELECT d.id, i.status FROM documents d"
                " LEFT JOIN insights i ON i.document_id = d.id"
                " WHERE d.id = %s AND d.deleted_at IS NULL"
                " FOR UPDATE OF d",
                (document_id,),
            )
            row = cur.fetchone()
            if row is None:
                return "no_such_document"
            if row[1] in END_STATES and not reprocess:
                return "already_done"
            cur.execute(
                "INSERT INTO jobs (document_id, traceparent) VALUES (%s, %s)"
                " ON CONFLICT (document_id)"
                " WHERE kind = 'process' AND status IN ('queued', 'running')"
                " DO NOTHING RETURNING id",
                (document_id, traceparent),
            )
            job = cur.fetchone()
            if job is None:
                return "already_queued"
            cur.execute(
                "INSERT INTO insights (document_id, status)"
                " SELECT id, 'processing' FROM documents WHERE id = %s"
                " ON CONFLICT (document_id) DO UPDATE SET status = 'processing',"
                " error_message = NULL, updated_at = now()",
                (document_id,),
            )
    except psycopg.errors.InvalidTextRepresentation:
        return "no_such_document"  # not a uuid
    logger.info(
        "document job queued",
        extra=_obs("job_queued", document_id=str(document_id), job_id=str(job[0]),
                   reprocess=reprocess),
    )  # fmt: skip
    return "queued"


def claim_next(conn, worker: str) -> Job | None:
    """The next job for this worker, or None when there is none."""
    while True:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "UPDATE jobs SET status = 'running', claimed_by = %(w)s,"
                " lease_until = now() + %(lease)s::interval,"
                " attempts = attempts + 1, updated_at = now(),"
                " claimed_at = COALESCE(claimed_at, now())"
                " WHERE id = (SELECT id FROM jobs"
                "   WHERE status = 'queued'"
                "      OR (status = 'running' AND lease_until < now())"
                "   ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)"
                " RETURNING id, document_id, attempts, run_id, traceparent, kind,"
                " reason, (SELECT org_id FROM documents d"
                " WHERE d.id = jobs.document_id), stop_requested_at IS NOT NULL",
                {"w": worker, "lease": LEASE},
            )
            row = cur.fetchone()
        if row is None:
            return None
        job = Job(
            str(row[0]), str(row[1]), row[2], row[3] and str(row[3]), row[4],
            kind=row[5], reason=row[6], org_id=row[7] and str(row[7]),
        )  # fmt: skip
        if row[8]:
            # Its worker died after a person asked to stop it: never resumed.
            try:
                end_stopped(conn, job, worker)
            except LostClaim:
                pass
            continue
        if job.attempts <= MAX_ATTEMPTS:
            logger.info(
                "document job claimed",
                extra=_obs("job_claimed", document_id=job.document_id,
                           job_id=job.id, attempt=job.attempts),
            )  # fmt: skip
            return job
        _park(conn, job, worker)


def _park(conn, job: Job, worker: str) -> None:
    message = PARKED.format(n=MAX_ATTEMPTS)
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET status = 'parked', claimed_by = NULL, lease_until = NULL,"
            " error = %s, updated_at = now()"
            " WHERE id = %s AND claimed_by = %s AND status = 'running'",
            (message, job.id, worker),
        )
        if cur.rowcount and job.kind == "process":
            # A re-check that keeps failing leaves the document as it was.
            _set_insight(cur, job.document_id, "failed", error=message)
    if job.run_id is not None:
        try:
            with resume_run(job.run_id) as run:
                run.finish("failed", error=message)
        except Exception:
            pass  # already ended, or gone with its document
    logger.error(
        "document job parked",
        extra=_obs("job_parked", document_id=job.document_id, job_id=job.id,
                   attempt=job.attempts),
    )  # fmt: skip


def _set_insight(cur, document_id, status, *, html=None, error=None) -> None:
    cur.execute(
        "INSERT INTO insights (document_id, status, html_insights,"
        " error_message)"
        " SELECT id, %(s)s, %(h)s, %(e)s FROM documents WHERE id = %(d)s"
        " ON CONFLICT (document_id) DO UPDATE SET status = EXCLUDED.status,"
        " html_insights = coalesce(EXCLUDED.html_insights, insights.html_insights),"
        " error_message = EXCLUDED.error_message, updated_at = now()",
        {"s": status, "h": html, "e": error, "d": document_id},
    )


# The claim is held while this worker has the running job and its lease
# hasn't run out: past it, another worker may take the job over at any time.
_HOLDS = (
    " WHERE id = %(job)s AND claimed_by = %(worker)s AND status = 'running'"
    " AND lease_until > now()"
)


def _held(
    cur, job: Job, worker: str, sql: str, params: dict, *, stoppable: bool = False
) -> None:
    """
    Run an UPDATE of the job that applies only while the claim is held.
    `stoppable`: nor once a person asked to stop the job (JobStopped), for
    the writes that store a run's outcome (complete, fail).
    """
    args = {**params, "job": job.id, "worker": worker}
    cur.execute(
        sql + _HOLDS + (" AND stop_requested_at IS NULL" if stoppable else ""), args
    )
    if cur.rowcount:
        return
    if stoppable:
        cur.execute("SELECT 1 FROM jobs" + _HOLDS + " AND stop_requested_at IS NOT NULL",
                    args)  # fmt: skip
        if cur.fetchone() is not None:
            raise JobStopped(f"job {job.id} was stopped")
    raise LostClaim(f"job {job.id} is no longer claimed by {worker}")


def renew_lease(conn, job: Job, worker: str) -> float:
    """Renew the job's lease; the seconds it now has left."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET lease_until = now() + %(lease)s::interval,"
            " updated_at = now()"
            + _HOLDS
            + " RETURNING extract(epoch FROM lease_until - now())",
            {"lease": LEASE, "job": job.id, "worker": worker},
        )
        row = cur.fetchone()
    if row is None:
        raise LostClaim(f"job {job.id} is no longer claimed by {worker}")
    return float(row[0])


def set_run(conn, job: Job, worker: str, run_id: str) -> None:
    with conn.transaction(), conn.cursor() as cur:
        _held(cur, job, worker, "UPDATE jobs SET run_id = %(run)s, updated_at = now()",
              {"run": run_id})  # fmt: skip


def audit_sampled(run_id: str, rate: float | None = None) -> bool:
    """
    Whether a checks_passed run goes back to a reviewer as an audit. The
    pick comes from a hash of the run's id, not a random draw, so a run
    resumed by another worker is picked the same way; over many runs it
    picks the given share (default AUDIT_SAMPLE_RATE). Nothing in such a
    document raised a signal, so only a sample checked value by value shows
    how many wrong values get through without one. See
    docs/adr/0011-clinician-review.md.
    """
    rate = AUDIT_SAMPLE_RATE if rate is None else rate
    digest = hashlib.sha256(f"audit-sample:{run_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def complete(
    conn, job: Job, worker: str, final: dict, *, run_id: str | None = None
) -> bool:
    """
    Store the run's result, in one transaction with ending the job: the
    end state and insight page on insights, the transcription as plain
    text in documents.extracted_markdown (a copy for reading; a reprocess
    reuses the transcribe steps of earlier runs, not this column), and,
    for a checks_passed run picked by audit_sampled, its audit sample. Returns
    whether it was picked.
    """
    sampled = (
        final["end_state"] == "checks_passed"
        and run_id is not None
        and final.get("domain") in domains.names()
        and audit_sampled(run_id)
    )
    with conn.transaction(), conn.cursor() as cur:
        _check_shown(cur, job.document_id)
        _held(cur, job, worker,
              "UPDATE jobs SET status = 'done', claimed_by = NULL,"
              " lease_until = NULL, error = NULL, updated_at = now()", {},
              stoppable=True)  # fmt: skip
        _set_insight(cur, job.document_id, final["end_state"],
                     html=final.get("insight_html"))  # fmt: skip
        cur.execute(
            "UPDATE documents SET extracted_markdown = %s, updated_at = now()"
            " WHERE id = %s",
            (plain_text(final.get("transcriptions", [])), job.document_id),
        )
        if sampled:
            cur.execute(
                "INSERT INTO audit_samples (run_id, document_id) VALUES (%s, %s)"
                " ON CONFLICT DO NOTHING",
                (run_id, job.document_id),
            )
    return sampled


def fail(conn, job: Job, worker: str, message: str) -> None:
    with conn.transaction(), conn.cursor() as cur:
        _check_shown(cur, job.document_id)
        _held(cur, job, worker,
              "UPDATE jobs SET status = 'failed', claimed_by = NULL,"
              " lease_until = NULL, error = %(e)s, updated_at = now()",
              {"e": message}, stoppable=True)  # fmt: skip
        _set_insight(cur, job.document_id, "failed", error=message)


# The job's own error once its document was deleted mid-run; nothing of the
# document's is written.
DELETED_MID_RUN = "the document was deleted"


def end_deleted(conn, job: Job, worker: str) -> None:
    """End the job of a document deleted mid-run, writing nothing of it."""
    with conn.transaction(), conn.cursor() as cur:
        _held(cur, job, worker,
              "UPDATE jobs SET status = 'failed', claimed_by = NULL,"
              " lease_until = NULL, error = %(e)s, updated_at = now()",
              {"e": DELETED_MID_RUN})  # fmt: skip


def end_stopped(conn, job: Job, worker: str) -> None:
    """
    End a job a person asked to stop, while this worker holds its claim: in
    one transaction the job and the document's insight become stopped, and
    its run ends stopped, closing the steps still running (ending it
    deletes its checkpoints, through the trigger on ended_at). A run that
    already ended on its own, its result not yet stored when the stop came,
    is marked stopped too: its result is never the document's. Raises
    LostClaim when the claim is gone (the next claim ends it instead).
    """
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "UPDATE jobs SET status = 'stopped', claimed_by = NULL,"
            " lease_until = NULL, error = NULL, updated_at = now()"
            + _HOLDS
            + " RETURNING run_id",
            {"job": job.id, "worker": worker},
        )
        row = cur.fetchone()
        if row is None:
            raise LostClaim(f"job {job.id} is no longer claimed by {worker}")
        run_id = row[0]
        if run_id is not None:
            cur.execute(
                "UPDATE pipeline_steps SET status = 'failed', ended_at = now(),"
                " error = coalesce(error, %s)"
                " WHERE run_id = %s AND status = 'running'",
                (STOPPED_MID_STEP, run_id),
            )
            cur.execute(
                "UPDATE pipeline_runs SET end_state = 'stopped',"
                " ended_at = coalesce(ended_at, now())"
                " WHERE id = %s AND end_state IS DISTINCT FROM 'stopped'",
                (run_id,),
            )
        _set_insight(cur, job.document_id, "stopped")
    logger.info(
        "document job stopped",
        extra=_obs("job_stopped", document_id=job.document_id, job_id=job.id,
                   run_id=run_id and str(run_id)),
    )  # fmt: skip


def stop(conn, document_id: str) -> str:
    """
    Stop the document's processing without deleting it. Returns "stopped"
    (its job was queued, and is now stopped, with the insight), "stopping"
    (its job is running: stop_requested_at is set, and its worker ends it),
    "not_running" (no process job open; a re-check calls no model and is
    never stopped) or "no_such_document" (none, or deleted). The document's
    row is locked as enqueue locks it, so a stop and a run's writes, which
    lock it too, never interleave. See docs/adr/0006-durable-traceable-runs.md.
    """
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM documents WHERE id = %s AND deleted_at IS NULL"
                " FOR UPDATE",
                (document_id,),
            )
            if cur.fetchone() is None:
                return "no_such_document"
            cur.execute(
                "SELECT id, status FROM jobs WHERE document_id = %s"
                " AND kind = 'process' AND status IN ('queued', 'running')"
                " FOR UPDATE",
                (document_id,),
            )
            row = cur.fetchone()
            if row is None:
                outcome, job_id = "not_running", None
            elif row[1] == "queued":
                outcome, job_id = "stopped", row[0]
                cur.execute(
                    "UPDATE jobs SET status = 'stopped', stop_requested_at = now(),"
                    " updated_at = now() WHERE id = %s",
                    (job_id,),
                )
                _set_insight(cur, document_id, "stopped")
            else:
                outcome, job_id = "stopping", row[0]
                cur.execute(
                    "UPDATE jobs SET stop_requested_at = coalesce(stop_requested_at,"
                    " now()), updated_at = now() WHERE id = %s",
                    (job_id,),
                )
    except psycopg.errors.InvalidTextRepresentation:
        return "no_such_document"  # not a uuid
    logger.info(
        "document stop requested",
        extra=_obs("job_stop_requested", document_id=str(document_id),
                   job_id=job_id and str(job_id), outcome=outcome),
    )  # fmt: skip
    if outcome == "stopping":
        signal_stop(str(document_id))
    return outcome


# The stop events of the jobs this process's worker is running, by
# document: the stop route sets one at once (a fast path), and the job's
# StopWatcher from the database (the truth).
_stop_events: dict[str, threading.Event] = {}
_stop_events_lock = threading.Lock()


def signal_stop(document_id: str) -> bool:
    """Set the stop event of the document's job if this process runs it."""
    with _stop_events_lock:
        event = _stop_events.get(document_id)
    if event is None:
        return False
    event.set()
    return True


class StopWatcher:
    """
    While a job runs, reads every `every` seconds whether a person asked to
    stop it, and sets `event` when they have. The event is what llm.py reads
    to cut off the model call in flight; the claim checks decide on their
    own, from the database.
    """

    def __init__(self, job: Job, *, every: float = STOP_POLL_S):
        self.job, self.every = job, every
        self.event = threading.Event()
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True,
                                        name="job-stop-watcher")  # fmt: skip

    def __enter__(self):
        with _stop_events_lock:
            _stop_events[self.job.document_id] = self.event
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._done.set()
        self._thread.join()
        with _stop_events_lock:
            if _stop_events.get(self.job.document_id) is self.event:
                del _stop_events[self.job.document_id]
        return False

    def _watch(self):
        conn = None
        try:
            while not self._done.wait(self.every):
                try:
                    if conn is None or conn.closed:
                        conn = connect()
                    row = conn.execute(
                        "SELECT stop_requested_at IS NOT NULL FROM jobs WHERE id = %s",
                        (self.job.id,),
                    ).fetchone()
                except Exception:
                    conn = None  # the next read connects again
                    continue
                if row is not None and row[0]:
                    self.event.set()
                    return
        finally:
            if conn is not None and not conn.closed:
                conn.close()


# -------------------------------------------------------------------
# Running a job
# -------------------------------------------------------------------
class Heartbeat:
    """
    Renews a job's lease every HEARTBEAT_S seconds until stopped. `lost` is
    set when the claim is gone, or when the lease has run out without a
    renewal (the database couldn't be reached): another worker may have
    taken the job over by then, so this one must not go on writing.
    """

    def __init__(self, job: Job, worker: str, *, every: float = HEARTBEAT_S):
        self.job, self.worker, self.every = job, worker, every
        self.lost = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._deadline = 0.0  # time.monotonic() when the lease runs out

    def __enter__(self):
        # Renewed once first, so the lease's end is known from the start.
        with connect() as conn:
            self._renewed(renew_lease(conn, self.job, self.worker))
        self._thread.start()
        return self

    def _renewed(self, seconds_left: float) -> None:
        self._deadline = time.monotonic() + seconds_left

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join()
        return False

    def _beat(self):
        while not self._stop.wait(self.every):
            try:
                with connect() as conn:
                    self._renewed(renew_lease(conn, self.job, self.worker))
            except LostClaim:
                self.lost.set()
                return
            except Exception:
                logger.exception(
                    "could not renew the job's lease",
                    extra=_obs("job_lease_not_renewed", job_id=self.job.id),
                )
                if time.monotonic() >= self._deadline:
                    self.lost.set()
                    return


class JobClaim:
    """
    A job's claim as its run checks it (observability.Run.claim): check(cur)
    raises LostClaim unless this worker still holds the job, with a lease
    that hasn't run out, locking the job's row for the rest of the
    transaction so no other worker can take it over until the write is
    done. It raises JobStopped instead once a person asked to stop the job,
    and DocumentDeleted once its document was deleted (which comes first).
    See docs/adr/0006-durable-traceable-runs.md.
    """

    def __init__(self, job: Job, worker: str, beat: Heartbeat):
        self.job, self.worker, self.beat = job, worker, beat

    def check(self, cur) -> None:
        if not self.beat.lost.is_set():
            cur.execute(
                # Qualified: the checkpointer's connection sees only its schema.
                # The document is locked too, so a delete waits for the write.
                "SELECT d.deleted_at IS NULL AS shown,"
                " j.stop_requested_at IS NOT NULL AS stop FROM public.jobs j"
                " JOIN public.documents d ON d.id = j.document_id"
                " WHERE j.id = %(job)s AND j.claimed_by = %(worker)s"
                " AND j.status = 'running' AND j.lease_until > now()"
                " FOR UPDATE OF j FOR SHARE OF d",
                {"job": self.job.id, "worker": self.worker},
            )
            row = cur.fetchone()
            # The checkpointer's cursor returns dicts, the run's tuples.
            if isinstance(row, dict):
                row = (row["shown"], row["stop"])
            if row is not None and row[0]:
                if row[1]:
                    # Still this worker's job: it ends it as stopped.
                    raise JobStopped(f"job {self.job.id} was stopped")
                return
            if row is not None:
                # Still this worker's job: it ends it, and deletes the
                # run's checkpoints (they hold the document's content).
                raise DocumentDeleted(f"document {self.job.document_id} was deleted")
            self.beat.lost.set()
        raise LostClaim(f"job {self.job.id} is no longer claimed by {self.worker}")


def document_state(conn, document_id: str) -> dict:
    """
    The graph's first state for a document: its file, who uploaded it, and
    what its run is told. Its domain is named only when a person chose it
    (the latest routing decision is a person's); otherwise the route step
    decides it. A "for <entity> X" hint gives what the hinted folder's pack
    expects, and the document's placement says whether filing may move it.
    What a pack's checks need of other documents is read for every pack
    that needs any, from the organisation's live documents of that domain;
    the route step keeps the one its domain needs. A deleted document is
    not processed. See docs/adr/0018-domain-packs.md and
    docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT d.storage_path, u.full_name FROM documents d"
            " LEFT JOIN staff_users u ON u.id = d.uploaded_by"
            " WHERE d.id = %s AND d.deleted_at IS NULL",
            (document_id,),
        )
        row = cur.fetchone()
        if row is None:
            raise LookupError("the document was deleted")
        path, uploader = row
        return _first_state(cur, document_id, path, uploader)


def _first_state(cur, document_id: str, path: str, uploader) -> dict:
    """document_state() once the document is known to be live."""
    cur.execute(
        "SELECT d.org_id, rt.outcome, d.folder_id, d.hint_folder_id, d.placed,"
        " f.domain,"
        " rt.decided_by, rt.evidence ->> 'source'"
        " FROM documents d"
        " LEFT JOIN LATERAL (SELECT outcome, decided_by, evidence FROM decisions x"
        "  WHERE x.document_id = d.id AND x.kind = 'route'"
        "  ORDER BY x.created_at DESC, x.id DESC LIMIT 1) rt ON true"
        " LEFT JOIN folders f ON f.id = d.hint_folder_id"
        " AND f.org_id = d.org_id AND f.deleted_at IS NULL"
        " WHERE d.id = %s",
        (document_id,),
    )
    org_id, chosen, folder_id, hint_id, placed, hint_domain, routed_by, source = (
        cur.fetchone()
    )
    domain = chosen if chosen and routed_by == "user" else route.UNDECIDED
    if hint_domain is None or (
        not placed and domain not in (route.UNDECIDED, hint_domain)
    ):
        hint_id = None  # Preserve the upload history, ignore incompatible hints.
    expected = expectation(cur, document_id) if placed or hint_id else None
    state = initial_state(
        document_id,
        file_path=path,
        uploaded_by=uploader,
        expected_patient=expected,
        domain=domain,
    )
    if domain != route.UNDECIDED:
        # A person chose or confirmed it: the run's route step says so.
        state["domain_source"] = (
            source if source in ("chosen", "confirmed") else "chosen"
        )
    state["placed"] = placement(
        placed=placed, folder_id=folder_id, hint_folder_id=hint_id
    )
    peers = {}
    for name in domains.names() if domain == route.UNDECIDED else [domain]:
        if name not in domains.names():
            continue
        cur.execute(
            "SELECT r.record FROM document_records r"
            " JOIN documents o ON o.id = r.document_id"
            " WHERE o.org_id = %s AND o.domain = %s AND o.id <> %s"
            " AND o.deleted_at IS NULL"
            " ORDER BY o.uploaded_at, o.id",
            (org_id, name, document_id),
        )
        found = domains.get(name).case_peers(
            [r for (r,) in cur.fetchall() if domains.of_record(r).name == name]
        )
        if found is not None:
            peers[name] = found
    if domain == route.UNDECIDED:
        if peers:
            state["peers_by_domain"] = peers
    elif domain in peers:
        state["case_peers"] = peers[domain]
    return state


def expectation(cur, document_id: str):
    """
    What the pack's checks expect of a document: a person's placement (a move by hand, or a hint applied) its folder's
    details, a hint not yet applied the hinted folder's, and nothing for a
    document filed by its printed name. A document moved into an entity's
    folder is so checked against that folder's details, as one uploaded
    "for" it is.
    See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    cur.execute(
        "SELECT d.placed, f.id, f.domain, f.kind, h.id, h.domain FROM documents d"
        " LEFT JOIN folders f ON f.id = d.folder_id AND f.org_id = d.org_id"
        " AND f.deleted_at IS NULL"
        " LEFT JOIN folders h ON h.id = d.hint_folder_id AND h.org_id = d.org_id"
        " AND h.deleted_at IS NULL AND (d.domain IS NULL OR h.domain = d.domain)"
        " WHERE d.id = %s",
        (document_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    placed, folder_id, folder_domain, kind, hint_id, hint_domain = row
    if placed and folder_id is not None and kind == "entity":
        if folder_domain in domains.names():
            return domains.get(folder_domain).folder_expectation(cur, str(folder_id))
        return None
    if not placed and hint_id is not None and hint_domain in domains.names():
        return domains.get(hint_domain).folder_expectation(cur, str(hint_id))
    return None


def placement(*, placed: bool, folder_id, hint_folder_id) -> str | None:
    """
    Where a person's placement of a document came from
    (pipeline/filing.PLACEMENTS), or None to file it by its printed name: a
    hint not yet applied, or applied, is the hint; any other placed folder
    was a move by hand.
    """
    if placed:
        if hint_folder_id is not None and folder_id == hint_folder_id:
            return filing.HINT
        return "moved"
    return filing.HINT if hint_folder_id is not None else None


def _open_run(conn, job: Job, worker: str, claim: "JobClaim", state: dict):
    """The job's run: the one it left off (after a takeover), or a new one.
    The claim is checked in the first write of either, and kept on the run."""
    if job.run_id is not None:
        try:
            run = resume_run(job.run_id, claim=claim)
            logger.info(
                "document job resumed its run",
                extra=_obs("job_resumed", job_id=job.id, run_id=job.run_id),
            )
            return run
        except LostClaim:
            raise
        except Exception:
            pass  # the run ended or is gone: start again
    pack = domains.of_state(state)
    run = start_run(
        job.document_id,
        document_graph.GRAPH_VERSION,
        claim=claim,
        pack=pack.name,
        pack_version=pack.version,
        parent=tracecontext.parse(job.traceparent),
    )
    try:
        set_run(conn, job, worker, run.id)
    except BaseException:
        run.close()
        raise
    return run


def _invoke(graph, run, state: dict) -> dict:
    """Run the graph for the run's thread, from its checkpoint if it has one."""
    config = {
        "recursion_limit": document_graph.RECURSION_LIMIT,
        "configurable": {"thread_id": run.id},
    }
    saved = graph.get_state(config)
    # A resumed run starts with no identifiers noted: note what its
    # checkpoint holds, so what it stores from now on is masked.
    # See docs/adr/0008-patient-data-protection.md.
    run.add_identifiers(*nodes.state_identifiers(saved.values or state))
    if saved.values and not saved.next:
        return saved.values  # it finished before the worker died
    # Each checkpoint is saved before the next node starts: one written later,
    # in the background, could find the job already taken over.
    return graph.invoke(None if saved.values else state, config, durability="sync")


def _delete_thread(saver, run_id: str) -> None:
    """
    The run's checkpoints, deleted once the graph has stopped: the run has
    ended, so it won't resume, and they hold document content. The database
    deletes them too when the run ends or goes with its document; this
    catches a checkpoint the graph wrote after its document was deleted.
    See docs/adr/0008-patient-data-protection.md.
    """
    try:
        saver.delete_thread(run_id)
    except Exception:
        logger.warning(
            "could not delete the run's checkpoints",
            extra=_obs("checkpoints_not_deleted", run_id=run_id),
        )


def process(
    job: Job,
    worker: str,
    *,
    build=None,
    heartbeat_s: float = HEARTBEAT_S,
    stop_poll_s: float = STOP_POLL_S,
):
    """
    Run one claimed job to its end. Errors are stored, not raised. `build`
    makes the graph from a checkpointer (default: pipeline.graph.build).
    """
    llm.forget_digests()  # a model may have been pulled again since the last run
    known: list[str] = []  # the entity's identifiers, once known
    with connect() as conn:
        try:
            state = document_state(conn, job.document_id)
            known = nodes.expected_identifiers(state)
            with (
                checkpoints.open_checkpointer() as saver,
                Heartbeat(job, worker, every=heartbeat_s) as beat,
                StopWatcher(job, every=stop_poll_s) as watcher,
            ):
                compiled = (build or document_graph.build)(checkpointer=saver)
                run_id = None
                try:
                    claim = JobClaim(job, worker, beat)
                    run = _open_run(conn, job, worker, claim, state)
                    run.add_identifiers(*nodes.expected_identifiers(state))
                    # A failure from here on is masked with every identifier
                    # the run has noted, the printed entity's included.
                    known = run.identifiers
                    saver.claim = claim
                    with run:
                        run_id = run.id
                        # A stop cuts off the model call in flight.
                        with llm.stop_on(watcher.event):
                            final = _invoke(compiled, run, state)
                        run.finish(final["end_state"])  # checks the claim
                finally:
                    # The checkpoints of a run this worker lost are the new
                    # owner's, who resumes from them.
                    if run_id is not None and not beat.lost.is_set():
                        # Still this worker's: the delete needs no claim check,
                        # which a document deleted mid-run would refuse.
                        saver.claim = None
                        _delete_thread(saver, run_id)
            sampled = complete(conn, job, worker, final, run_id=run_id)
            logger.info(
                "document job completed",
                extra=_obs("job_completed", document_id=job.document_id,
                           job_id=job.id, end_state=final["end_state"],
                           audit_sampled=sampled),
            )  # fmt: skip
        except DocumentDeleted:
            logger.info(
                "document job stopped: its document was deleted",
                extra=_obs(
                    "job_document_deleted", document_id=job.document_id, job_id=job.id
                ),
            )
            try:
                end_deleted(conn, job, worker)
            except LostClaim:
                pass
        except (JobStopped, llm.CallStopped):
            _end_stopped_quietly(conn, job, worker)
        except LostClaim:
            logger.warning(
                "document job lost its claim; its result is not saved",
                extra=_obs(
                    "job_claim_lost", document_id=job.document_id, job_id=job.id
                ),
            )
        except Exception as e:
            logger.exception(
                "document job failed",
                extra=_obs("job_failed", document_id=job.document_id, job_id=job.id),
            )
            try:
                # Shown to the user and stored on the job: identifiers masked.
                message = redact(str(e) or type(e).__name__, known)
                fail(conn, job, worker, message)
            except DocumentDeleted:
                try:
                    end_deleted(conn, job, worker)
                except LostClaim:
                    pass
            except JobStopped:
                _end_stopped_quietly(conn, job, worker)
            except LostClaim:
                pass


def _end_stopped_quietly(conn, job: Job, worker: str) -> None:
    """end_stopped, for a worker that saw the stop; a lost claim is left to
    the next claim, which ends the job as stopped."""
    try:
        end_stopped(conn, job, worker)
    except LostClaim:
        logger.warning(
            "document job lost its claim before it could end as stopped",
            extra=_obs("job_claim_lost", document_id=job.document_id, job_id=job.id),
        )


# -------------------------------------------------------------------
# Re-checks: the checks across documents, without a model
# -------------------------------------------------------------------
def enqueue_recheck(
    conn, document_id: str, reason: str, *, traceparent: str | None = None
) -> str:
    """
    Queue a re-check of the document for `reason` (pipeline/recheck.REASONS).
    Returns "queued", "already_queued" (one waits already: it reads
    everything when it runs, so it covers this change) or
    "no_such_document". A deleted document is re-checked only for its
    delete, which re-checks the documents whose checks it was part of.
    """
    if reason not in recheck.REASONS:
        raise ValueError(f"not a re-check reason: {reason!r}")
    try:
        with conn.transaction(), conn.cursor() as cur:
            cur.execute(
                "SELECT deleted_at IS NOT NULL FROM documents WHERE id = %s",
                (document_id,),
            )
            row = cur.fetchone()
            if row is None or (row[0] and reason != "deleted"):
                return "no_such_document"
            cur.execute(
                "INSERT INTO jobs (document_id, traceparent, kind, reason)"
                " VALUES (%s, %s, 'recheck', %s)"
                " ON CONFLICT (document_id)"
                " WHERE kind = 'recheck' AND status = 'queued'"
                " DO NOTHING RETURNING id",
                (document_id, traceparent, reason),
            )
            job = cur.fetchone()
    except psycopg.errors.InvalidTextRepresentation:
        return "no_such_document"
    if job is None:
        return "already_queued"
    logger.info(
        "re-check queued",
        extra=_obs("recheck_queued", document_id=str(document_id),
                   job_id=str(job[0]), reason=reason),
    )  # fmt: skip
    return "queued"


@dataclass(frozen=True)
class _Target:
    document_id: str
    org_id: str
    domain: str | None
    deleted: bool
    placed: bool


def _target(cur, document_id: str) -> _Target | None:
    cur.execute(
        "SELECT d.org_id, d.domain, d.deleted_at IS NOT NULL, d.placed"
        " FROM documents d WHERE d.id = %s",
        (document_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    org, domain, deleted, placed = row
    return _Target(str(document_id), str(org), domain, deleted, bool(placed))


def _scope(cur, t: _Target) -> list[tuple[str, dict]]:
    """
    The live documents whose records a context check of `t`'s pack reads
    beside `t`'s: the organisation's of its domain. (id, record), oldest
    first.
    """
    cur.execute(
        "SELECT d.id, r.record FROM documents d"
        " JOIN document_records r ON r.document_id = d.id"
        " WHERE d.org_id = %s AND d.domain = %s AND d.deleted_at IS NULL"
        " ORDER BY d.uploaded_at, d.id",
        (t.org_id, t.domain),
    )
    return [
        (str(i), rec)
        for i, rec in cur.fetchall()
        if domains.of_record(rec).name == t.domain
    ]


def _refile(cur, conn, pack, t: _Target, record) -> bool | None:
    """
    File a corrected document again by its corrected printed name, unless a
    person placed it. Returns whether it now sits in
    Unassigned, or None when filing wasn't decided again. A changed folder
    is written to the trail as a rule's decision made after a correction.
    """
    from observability.decisions import record_decision
    from pipeline import store

    filed = recheck.refiling(pack, record, domain=t.domain, placed=t.placed)
    if filed is None:
        return None
    cur.execute("SELECT folder_id FROM documents WHERE id = %s", (t.document_id,))
    before = cur.fetchone()[0]
    decision = store.apply_filing(
        conn, filed.decision(t.document_id), filed, domain=t.domain
    )
    if decision.target_id is not None and str(decision.target_id) != str(before):
        record_decision(conn, decision)
    return decision.outcome == filing.UNASSIGNED


def _recheck_one(conn, job: Job, worker: str, t: _Target, scope, *, refile: bool):
    """
    Re-check one document in one transaction under the job's claim, and
    return what changed (recheck.Rechecked) or None when it is left to its
    run (still processing, failed, never read) or gone.
    """
    pack = domains.get(t.domain)
    with conn.transaction(), conn.cursor() as cur:
        _held(cur, job, worker, "UPDATE jobs SET updated_at = now()", {})
        cur.execute(
            "SELECT r.record, i.status FROM document_records r"
            " JOIN documents d ON d.id = r.document_id"
            " LEFT JOIN insights i ON i.document_id = r.document_id"
            " WHERE r.document_id = %s AND d.deleted_at IS NULL"
            " FOR UPDATE OF r FOR SHARE OF d",
            (t.document_id,),
        )
        row = cur.fetchone()
        if row is None or row[1] not in recheck.RECHECKED:
            return None
        data, status = row
        if domains.of_record(data).name != t.domain:
            return None  # replaced since the scope was read
        unfiled = None
        if refile:
            unfiled = _refile(cur, conn, pack, t, pack.load_record(data))
        context = pack.context_checks
        peers = None
        if context is not None and context.by_peers:
            peers = pack.case_peers([r for i, r in scope if i != t.document_id])
        done = recheck.recheck(
            pack, data, status=status, expected=expectation(cur, t.document_id),
            peers=peers, unfiled=unfiled,
        )  # fmt: skip
        if not done.changed:
            return done
        new = done.record.model_dump(mode="json")
        cur.execute(
            "UPDATE document_records SET record = %s, updated_at = now()"
            " WHERE document_id = %s",
            (Jsonb(new), t.document_id),
        )
        _set_insight(cur, t.document_id, done.status_to,
                     html=pack.reviewed_page(pack.load_record(new)))  # fmt: skip
        details = {
            "job_id": job.id,
            "reason": job.reason,
            "signals_added": len(done.added),
            "signals_removed": len(done.removed),
            "status_from": done.status_from,
            "status_to": done.status_to,
        }
        cur.execute(
            "INSERT INTO audit_events (org_id, action, target_type, target_id,"
            " outcome, details)"
            " SELECT org_id, 'document_rechecked', 'document', %s, 'success',"
            " %s::jsonb FROM document_owners WHERE document_id = %s",
            (t.document_id, json.dumps(details), t.document_id),
        )
    return done


def run_recheck(conn, job: Job, worker: str) -> list[tuple[str, recheck.Rechecked]]:
    """
    A re-check job's work: the document itself (unless it was deleted),
    filed again when a correction may have changed its printed name, then,
    when its pack's context checks read other documents, each of those, in
    turn. Returns (document id, what changed) for each document changed.
    """
    with conn.cursor() as cur:
        t = _target(cur, job.document_id)
        if t is None or t.domain not in domains.names():
            return []
        pack = domains.get(t.domain)
        context = pack.context_checks
        scope = _scope(cur, t) if context is not None and context.by_peers else []
    changed = []
    order = [] if t.deleted else [t]
    if context is not None and context.by_peers:
        with conn.cursor() as cur:
            order += [
                p for i, _ in scope if i != t.document_id
                if (p := _target(cur, i)) is not None and p.domain == t.domain
            ]  # fmt: skip
    for n, target in enumerate(order):
        refile = n == 0 and not t.deleted and job.reason == "corrected"
        done = _recheck_one(conn, job, worker, target, scope, refile=refile)
        if done is not None and done.changed:
            changed.append((target.document_id, done))
            new = done.record.model_dump(mode="json")
            scope = [(i, new if i == target.document_id else r) for i, r in scope]
    return changed


def recheck_job(job: Job, worker: str, *, heartbeat_s: float = HEARTBEAT_S) -> None:
    """Run one claimed re-check job to its end; errors are stored, not raised."""
    started = datetime.now(timezone.utc)
    status = "failed"
    with connect() as conn:
        try:
            with Heartbeat(job, worker, every=heartbeat_s):
                changed = run_recheck(conn, job, worker)
            with conn.transaction(), conn.cursor() as cur:
                _held(cur, job, worker,
                      "UPDATE jobs SET status = 'done', claimed_by = NULL,"
                      " lease_until = NULL, error = NULL, updated_at = now()",
                      {})  # fmt: skip
            status = "done"
            logger.info(
                "re-check completed",
                extra=_obs("recheck_completed", document_id=job.document_id,
                           job_id=job.id, reason=job.reason,
                           documents_changed=len(changed)),
            )  # fmt: skip
        except LostClaim:
            logger.warning(
                "re-check lost its claim; the rest is left to its new owner",
                extra=_obs("recheck_claim_lost", document_id=job.document_id,
                           job_id=job.id),
            )  # fmt: skip
        except Exception as e:
            logger.exception(
                "re-check failed",
                extra=_obs("recheck_failed", document_id=job.document_id,
                           job_id=job.id),
            )  # fmt: skip
            try:
                with conn.transaction(), conn.cursor() as cur:
                    _held(cur, job, worker,
                          "UPDATE jobs SET status = 'failed', claimed_by = NULL,"
                          " lease_until = NULL, error = %(e)s, updated_at = now()",
                          {"e": type(e).__name__})  # fmt: skip
            except LostClaim:
                pass
    export.export_recheck(
        job.traceparent, org_id=job.org_id, job_id=job.id, document_id=job.document_id,
        reason=job.reason, start=started, end=datetime.now(timezone.utc),
        status=status,
    )  # fmt: skip


# -------------------------------------------------------------------
# The worker
# -------------------------------------------------------------------
class Worker:
    """
    One thread taking jobs in turn: one Ollama job at a time per process.
    `after_job(job)`, if given, runs in the same thread after each job
    (whatever its outcome), so work it starts doesn't compete with the next
    document for the model; an error in it is logged, never raised.
    `idle()`, if given, runs in it when no job waits, at the start and then
    at most every IDLE_S.
    `replays`, if given (replays.Replays), are run in it when no job waits,
    one at a time, so a replay asked for from the trace screen never runs
    beside a document (docs/adr/0006-durable-traceable-runs.md).
    """

    def __init__(
        self, *, poll_s: float = POLL_S, after_job=None, idle=None, replays=None
    ):
        self.name = worker_id()
        self.poll_s = poll_s
        self.after_job = after_job
        self.idle = idle
        self.replays = replays
        # What the thread is doing, for the metrics page: a job's kind,
        # "replay", "idle_work", or None while it waits.
        self.running: str | None = None
        self._idle_at = float("-inf")  # time.monotonic() of the last idle()
        self.wake = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="document-jobs",
                                        daemon=True)  # fmt: skip

    def start(self) -> None:
        self._thread.start()

    def stop(self, timeout: float | None = None) -> None:
        self._stop.set()
        self.wake.set()
        self._thread.join(timeout)

    def _after(self, job: Job) -> None:
        if self.after_job is None:
            return
        try:
            self.after_job(job)
        except Exception:
            logger.exception("the work after a job failed",
                             extra=_obs("after_job_error", job_id=job.id,
                                        document_id=job.document_id))  # fmt: skip

    def _document_running(self, running: bool) -> None:
        if self.replays is not None:
            self.replays.document_running = running

    def _idle(self) -> None:
        if self.idle is None or time.monotonic() - self._idle_at < IDLE_S:
            return
        self._idle_at = time.monotonic()
        self.running = "idle_work"
        try:
            self.idle()
        except Exception:
            logger.exception("the worker's idle work failed",
                             extra=_obs("idle_work_error"))  # fmt: skip

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                with connect() as conn:
                    job = claim_next(conn, self.name)
                self.running = job.kind if job is not None else None
                if job is not None and job.kind == "recheck":
                    recheck_job(job, self.name)
                    continue
                if job is not None:
                    self._document_running(True)
                    try:
                        process(job, self.name)
                        self._after(job)
                    finally:
                        self._document_running(False)
                    continue
                # One replay at a time: a document queued while it ran goes
                # before the next. See docs/adr/0006-durable-traceable-runs.md.
                if self.replays is not None:
                    self.running = "replay"
                    if self.replays.run_pending(limit=1):
                        continue
                    self.running = None
                self._idle()
            except Exception:
                logger.exception("the job worker hit an error",
                                 extra=_obs("worker_error"))  # fmt: skip
            self.running = None
            self.wake.wait(self.poll_s)
            self.wake.clear()
