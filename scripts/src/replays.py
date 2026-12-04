"""
Replays asked for from the app's trace screen.

A replay runs the same code as `python -m pipeline.replay <step_id>`
(pipeline/replay.py) and keeps the comparison it prints, for the screen to
show beside the step. It shares the document worker's turn at the models:
the worker runs queued replays one at a time, only when no document is
waiting, so a replay never slows a document down or puts two calls on
Ollama at once. Nothing is written to the database; results are kept in
this process's memory, the most recent few for an hour, and are lost on a
restart. See docs/adr/0006-durable-traceable-runs.md.

A result holds document content (the stored and replayed replies), so it
is only ever returned to the API, which checks the organisation and audits
each read; logs get the step id and the outcome, never the text.
"""

import logging
import threading
import time
from dataclasses import dataclass, field

from pipeline import replay as pipeline_replay

logger = logging.getLogger(__name__)


def _obs(event: str, **fields) -> dict:
    return {"obs": {"event": event, **fields}}


KEEP = 20  # finished replays kept
KEEP_S = 3600.0  # for this long

# What a failure says when it isn't a ReplayError (whose message names the
# reason without document content): only the kind of error.
FAILED = "the replay failed ({})"


@dataclass
class _Entry:
    step_id: str
    status: str = "queued"  # queued, running, done, failed
    requested_at: float = 0.0
    finished_at: float | None = None
    result: dict | None = None
    error: str | None = None
    seq: int = field(default=0)


def _result(r: pipeline_replay.Replay) -> dict:
    return {
        "node": r.node,
        "page": r.page,
        "stored_model": r.stored_model,
        "models": list(r.models),
        "prompt_name": r.prompt_name,
        "prompt_current": r.prompt_current,
        "same": r.same,
        "diff": r.diff(),
    }


class Replays:
    """
    The queue of replays and their results. `request` and `get` are called
    from the service's request threads; `run_pending` from the worker's.
    `wake`, if given, is called when a replay is queued (the worker's wake
    event). `document_running` says whether the worker is reading a
    document now, for the screen's "waiting" line.
    """

    def __init__(self, *, run=None, clock=time.monotonic, wake=None):
        self._run = run or pipeline_replay.replay
        self._clock = clock
        self.wake = wake
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._seq = 0
        self.document_running = False

    def _forget_old(self) -> None:
        now = self._clock()
        done = [e for e in self._entries.values() if e.finished_at is not None]
        for e in done:
            if now - e.finished_at > KEEP_S:
                del self._entries[e.step_id]
        done = sorted(
            (e for e in self._entries.values() if e.finished_at is not None),
            key=lambda e: e.finished_at,
        )
        for e in done[: max(0, len(done) - KEEP)]:
            del self._entries[e.step_id]

    def _view(self, e: _Entry) -> dict:
        ahead = sum(
            1
            for o in self._entries.values()
            if o.status in ("queued", "running") and o.seq < e.seq
        )
        out = {"step_id": e.step_id, "status": e.status}
        if e.status == "queued":
            out["ahead"] = ahead
            out["waiting_for_document"] = self.document_running
        if e.status == "done":
            out["result"] = e.result
        if e.status == "failed":
            out["error"] = e.error
        return out

    def request(self, step_id: str) -> dict:
        """
        Queue a replay of the step, unless one is queued or running; a
        finished one is replaced by a new one.
        """
        with self._lock:
            self._forget_old()
            e = self._entries.get(step_id)
            if e is None or e.status in ("done", "failed"):
                self._seq += 1
                e = _Entry(step_id, requested_at=self._clock(), seq=self._seq)
                self._entries[step_id] = e
                logger.info("replay requested", extra=_obs("replay_requested",
                                                           step_id=step_id))  # fmt: skip
            view = self._view(e)
        if self.wake is not None:
            self.wake()
        return view

    def get(self, step_id: str) -> dict | None:
        with self._lock:
            self._forget_old()
            e = self._entries.get(step_id)
            return None if e is None else self._view(e)

    def _next(self) -> _Entry | None:
        with self._lock:
            queued = [e for e in self._entries.values() if e.status == "queued"]
            if not queued:
                return None
            e = min(queued, key=lambda e: e.seq)
            e.status = "running"
            return e

    def run_pending(self, limit: int | None = None) -> int:
        """Run the queued replays in order, one at a time, at most `limit` of
        them; how many ran."""
        ran = 0
        while (limit is None or ran < limit) and (e := self._next()) is not None:
            ran += 1
            result, error = None, None
            try:
                result = _result(self._run(e.step_id))
            except pipeline_replay.ReplayError as exc:
                error = str(exc)
            except Exception as exc:
                error = FAILED.format(type(exc).__name__)
                logger.exception("replay failed", extra=_obs("replay_error",
                                                             step_id=e.step_id))  # fmt: skip
            with self._lock:
                e.status = "done" if error is None else "failed"
                e.result, e.error = result, error
                e.finished_at = self._clock()
            logger.info("replay finished", extra=_obs("replay_finished",
                                                      step_id=e.step_id,
                                                      status=e.status))  # fmt: skip
        return ran
