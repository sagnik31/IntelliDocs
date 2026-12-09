"""Replays from the trace screen: the queue, the worker's turn and the routes."""

import threading
import uuid
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

import document_jobs as jobs
import insights_service as service
import replays
from pipeline.replay import Replay, ReplayError

TOKEN = "test-internal-token"
STEP = str(uuid.uuid4())
OTHER = str(uuid.uuid4())


def a_replay(step_id: str, replayed: str = "b") -> Replay:
    return Replay(
        step_id=step_id,
        node="parse",
        page=2,
        stored_model="qwen3.5:4b",
        prompt_name="parse_lab_report",
        prompt_current=True,
        stored="a",
        replayed=replayed,
        models=["qwen3.5:4b"],
    )


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_a_replay_is_queued_then_run_once_and_its_comparison_kept():
    ran = []
    woken = []
    q = replays.Replays(
        run=lambda s: ran.append(s) or a_replay(s), wake=lambda: woken.append(1)
    )

    assert q.request(STEP) == {
        "step_id": STEP,
        "status": "queued",
        "ahead": 0,
        "waiting_for_document": False,
    }
    # Asked again while queued: the same replay, not a second one.
    assert q.request(STEP)["status"] == "queued"
    assert len(woken) == 2
    assert q.get(OTHER) is None

    assert q.run_pending() == 1
    assert ran == [STEP]
    view = q.get(STEP)
    assert view["status"] == "done"
    assert view["result"]["same"] is False
    assert view["result"]["diff"][:2] == ["--- stored", "+++ replayed"]
    assert view["result"]["models"] == ["qwen3.5:4b"]
    assert q.run_pending() == 0

    # Asked again once done: a new replay.
    assert q.request(STEP)["status"] == "queued"


def test_replays_run_in_the_order_asked_and_say_whats_ahead():
    q = replays.Replays(run=a_replay)
    q.request(STEP)
    q.document_running = True
    view = q.request(OTHER)
    assert view["ahead"] == 1 and view["waiting_for_document"] is True
    order = []
    q._run = lambda s: order.append(s) or a_replay(s)
    q.run_pending()
    assert order == [STEP, OTHER]


def test_a_failed_replay_says_why_without_document_content():
    def fail(step_id):
        if step_id == STEP:
            raise ReplayError("the step is still running")
        raise RuntimeError("the reply quoted Asha Rao")

    q = replays.Replays(run=fail)
    q.request(STEP)
    q.request(OTHER)
    q.run_pending()
    assert q.get(STEP) == {
        "step_id": STEP,
        "status": "failed",
        "error": "the step is still running",
    }
    assert q.get(OTHER)["error"] == "the replay failed (RuntimeError)"


def test_finished_replays_are_forgotten_after_an_hour_or_beyond_the_last_few():
    clock = Clock()
    q = replays.Replays(run=a_replay, clock=clock)
    q.request(STEP)
    q.run_pending()
    clock.now += replays.KEEP_S + 1
    assert q.get(STEP) is None

    steps = [str(uuid.uuid4()) for _ in range(replays.KEEP + 2)]
    for s in steps:
        q.request(s)
        q.run_pending()
        clock.now += 1
    assert q.get(steps[0]) is None and q.get(steps[1]) is None
    assert q.get(steps[-1])["status"] == "done"


# -------------------------------------------------------------------
# The worker's turn
# -------------------------------------------------------------------
def test_the_worker_runs_replays_only_when_no_document_waits(monkeypatch):
    events = []
    waiting = ["job-1"]

    @contextmanager
    def fake_connect():
        yield None

    def claim(conn, name):
        return jobs.Job("job-1", "doc-1", 1, None) if waiting else None

    def process(job, name):
        events.append(("document", q.document_running))
        waiting.clear()

    monkeypatch.setattr(jobs, "connect", fake_connect)
    monkeypatch.setattr(jobs, "claim_next", claim)
    monkeypatch.setattr(jobs, "process", process)
    done = threading.Event()

    def run(step_id):
        events.append(("replay", q.document_running))
        done.set()
        return a_replay(step_id)

    q = replays.Replays(run=run)
    q.request(STEP)  # asked before the worker starts, while a document waits
    worker = jobs.Worker(poll_s=0.05, replays=q)
    q.wake = worker.wake.set
    worker.start()
    try:
        assert done.wait(5)
    finally:
        worker.stop(timeout=5)
    assert events == [("document", True), ("replay", False)]
    assert q.document_running is False


def test_a_document_queued_during_a_replay_goes_before_the_next(monkeypatch):
    events, waiting = [], []

    @contextmanager
    def fake_connect():
        yield None

    def claim(conn, name):
        return jobs.Job("job-1", "doc-1", 1, None) if waiting else None

    def process(job, name):
        events.append("document")
        waiting.clear()

    monkeypatch.setattr(jobs, "connect", fake_connect)
    monkeypatch.setattr(jobs, "claim_next", claim)
    monkeypatch.setattr(jobs, "process", process)
    done = threading.Event()

    def run(step_id):
        events.append(f"replay-{1 if step_id == STEP else 2}")
        if step_id == STEP:
            waiting.append("job-1")  # a document is uploaded meanwhile
        else:
            done.set()
        return a_replay(step_id)

    q = replays.Replays(run=run)
    q.request(STEP)
    q.request(OTHER)
    worker = jobs.Worker(poll_s=0.05, replays=q)
    q.wake = worker.wake.set
    worker.start()
    try:
        assert done.wait(5)
    finally:
        worker.stop(timeout=5)
    assert events == ["replay-1", "document", "replay-2"]


def test_a_limit_runs_only_that_many_replays():
    q = replays.Replays(run=a_replay)
    q.request(STEP)
    q.request(OTHER)
    assert q.run_pending(limit=1) == 1
    assert q.get(STEP)["status"] == "done" and q.get(OTHER)["status"] == "queued"
    assert q.run_pending() == 1


# -------------------------------------------------------------------
# The routes
# -------------------------------------------------------------------
@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    return TestClient(service.app)


def test_the_routes_queue_and_answer_with_the_token_only(client):
    queue = replays.Replays(run=a_replay)
    service.app.state.replays = queue
    try:
        h = {"X-Internal-Token": TOKEN}
        assert (
            client.post("/internal/replay", json={"step_id": STEP}).status_code == 401
        )
        assert client.get(f"/internal/replay/{STEP}").status_code == 401
        assert client.get(f"/internal/replay/{STEP}", headers=h).status_code == 404

        r = client.post("/internal/replay", json={"step_id": STEP}, headers=h)
        assert r.status_code == 200 and r.json()["status"] == "queued"
        queue.run_pending()
        r = client.get(f"/internal/replay/{STEP}", headers=h)
        assert r.json()["status"] == "done" and r.json()["result"]["page"] == 2

        bad = client.post("/internal/replay", json={"step_id": "x"}, headers=h)
        assert bad.status_code == 422
        assert client.get("/internal/replay/x", headers=h).status_code == 422
    finally:
        service.app.state.replays = None


def test_without_a_worker_there_are_no_replays(client):
    service.app.state.replays = None
    r = client.post(
        "/internal/replay", json={"step_id": STEP}, headers={"X-Internal-Token": TOKEN}
    )
    assert r.status_code == 503


def test_the_frozen_service_runs_the_replay_command(monkeypatch):
    """intellidocs-ai.exe --replay <id>, which `intellidocs.exe replay` starts."""
    import importlib.util
    from pathlib import Path

    from pipeline import replay as pipeline_replay

    path = Path(__file__).parents[2] / "packaging" / "windows" / "intellidocs_ai.py"
    spec = importlib.util.spec_from_file_location("intellidocs_ai_entry", path)
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    seen = []
    monkeypatch.setattr(pipeline_replay, "main", lambda argv: seen.append(argv) or 1)
    assert entry.main(["--replay", STEP]) == 1
    assert seen == [[STEP]]
