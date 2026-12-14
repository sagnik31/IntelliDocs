"""
Recorded model replies (cassettes), so an eval can run the real graph
without Ollama.

A recording client wraps the Ollama client during a live eval and stores
every reply with what produced it; a replay client stands in for Ollama
and answers each request from the recording. Both sit where llm.py keeps
its client (`llm._client`), so everything above them (the breaker, the
model call rows, the graph) runs as it does live.

Each reply is keyed by the model tag and a hash of the whole request: the
messages (a page image by its SHA-256), the generation options, the
output schema and the tools offered, if any. A reply that called tools
keeps its calls, and a replay sends them back as Ollama does. So a changed prompt, a changed page, a changed option or a
changed schema is a miss, and a miss is an error (`CassetteMiss`) that says
which part differs from the nearest recording and to re-record, which is a
live run. Each entry also keeps the model digest it was recorded with, the
prompt hash (the system and instruction text), the input hash (pages
and document text) and the seed the request sent, so a replay can be refused when the installed model is
not the one recorded (`expect_digests`).

An embedding request (the router model's, llm.embed) is keyed the same
way, its texts as the input, and its entry keeps the vectors. A replay
with no recording for one raises like any miss: a replayed recorded
document must be routed by the rules, which make no model call.

A call that failed (a time-out, a dropped connection, an error reply) is
recorded as a failure and fails again in a replay, so what the run did next
is replayed too; a later live run never reuses one. Each entry keeps the
seconds its call took, and `clock_of` gives a replay the time the live run
had spent, for code with a deadline (chat/engine.py).

Cassettes hold reply text, which for the synthetic dataset is synthetic
case content; never record a real document.
"""

from contextvars import ContextVar
import hashlib
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import httpx
import ollama
from pydantic import ValidationError

CASSETTE_VERSION = 1

# The counts and timings Ollama puts on a reply's final chunk.
DONE_FIELDS = (
    "prompt_eval_count",
    "eval_count",
    "total_duration",
    "load_duration",
    "prompt_eval_duration",
    "eval_duration",
)


# What a failed model call raises (llm.MODEL_ERRORS, and a chunk that can't be
# read, which llm.py takes as one of them).
CALL_ERRORS = (
    ollama.ResponseError,
    ConnectionError,
    httpx.TransportError,
    json.JSONDecodeError,
    UnicodeDecodeError,
    ValidationError,
)


replay_observer = ContextVar("replay_observer", default=None)


class CassetteMiss(RuntimeError):
    """A request with no recording: re-record with a live run."""


def _sha(data) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _image(image) -> str:
    if isinstance(image, bytes | bytearray):
        return "sha256:" + _sha(bytes(image))
    return str(image)


def _message(m: dict) -> dict:
    out = {k: v for k, v in m.items() if k != "images"}
    if m.get("images"):
        out["images"] = [_image(i) for i in m["images"]]
    return out


@dataclass(frozen=True)
class RequestKey:
    model: str
    request: str  # the whole request
    prompt: str  # system and instruction text
    input: str  # page images and the document's own text
    options: str  # generation options and output schema


def request_key(*, model, messages, options, format=None, tools=None) -> RequestKey:
    """
    The hashes of one chat request. The prompt is the text of the system
    messages and of a user message's text when it carries no image; the
    input is every image and every other message. A repair's findings and
    an earlier reply count as input.
    """
    msgs = [_message(m) for m in messages]
    prompt = [m["content"] for m in msgs if m.get("role") == "system"]
    inputs = [m for m in msgs if m.get("role") != "system"]
    opts = {"options": options, "format": format}
    if tools is not None:  # absent from the key of a call without tools
        opts["tools"] = tools
    return RequestKey(
        model=model,
        request=_sha(_canonical({"model": model, "messages": msgs, **opts})),
        prompt=_sha(_canonical(prompt)),
        input=_sha(_canonical(inputs)),
        options=_sha(_canonical(opts)),
    )


def embed_key(*, model, input, truncate=True) -> RequestKey:
    """The hashes of one embedding request: its texts are the input."""
    return request_key(
        model=model,
        messages=[{"role": "user", "content": t} for t in input],
        options={"embed": True, "truncate": truncate},
    )


def _embedded(entry: "Entry"):
    return SimpleNamespace(
        embeddings=entry.embeddings, **{f: entry.done.get(f) for f in DONE_FIELDS}
    )


@dataclass
class Entry:
    model: str
    digest: str | None
    request: str
    prompt: str
    input: str
    options: str
    reply: str
    done_reason: str | None
    done: dict = field(default_factory=dict)
    # The reply's tool calls, as {"name", "arguments"}; empty for text.
    tool_calls: list = field(default_factory=list)
    # The sampling seed the request sent (also inside the options hash), so a
    # cassette says on its face which seed it was recorded with.
    seed: int | None = None
    # An embedding request's vectors, one per text; None for a chat reply.
    embeddings: list | None = None
    # A failed call: {"type", "status"}, the status an error reply's, else None.
    # Never its message, which may quote the document.
    error: dict | None = None
    # How long the call took, as the caller saw it.
    seconds: float | None = None

    def as_dict(self) -> dict:
        data = dict(self.__dict__)
        for name in ("embeddings", "error", "seconds"):
            if data[name] is None:  # an entry without one is stored as before
                del data[name]
        return data

    def took(self) -> float:
        if self.seconds is not None:
            return self.seconds
        return self.done.get("total_duration", 0) / 1e9


def _failure(error: BaseException) -> dict:
    status = error.status_code if isinstance(error, ollama.ResponseError) else None
    return {"type": type(error).__name__, "status": status}


def _raise_recorded(entry: Entry) -> None:
    """Fail as the recorded call did, when it did."""
    if entry.error is None:
        return
    said = f"recorded failure: {entry.error['type']}"
    if entry.error["status"] is not None:
        raise ollama.ResponseError(said, entry.error["status"])
    raise ConnectionError(said)


@dataclass
class Cassette:
    """The recorded replies of one eval run of one document (or more)."""

    entries: list[Entry] = field(default_factory=list)

    source: Path | None = field(default=None, compare=False, repr=False)

    @classmethod
    def load(cls, path: Path) -> "Cassette":
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != CASSETTE_VERSION:
            raise ValueError(f"{path}: cassette version {data.get('version')!r}")
        return cls([Entry(**e) for e in data["entries"]], source=path)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "version": CASSETTE_VERSION,
            "entries": [e.as_dict() for e in self.entries],
        }
        path.write_text(
            json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def digests(self) -> dict[str, str | None]:
        return {e.model: e.digest for e in self.entries}


def _chunks(reply: str, done_reason: str | None, done: dict, tool_calls=()) -> Iterator:
    """The reply as a stream of one content chunk and a final chunk."""
    yield SimpleNamespace(
        message=SimpleNamespace(content=reply, tool_calls=None),
        done=False,
        done_reason=None,
    )
    calls = [
        SimpleNamespace(
            function=SimpleNamespace(name=c["name"], arguments=c["arguments"])
        )
        for c in tool_calls
    ]
    yield SimpleNamespace(
        message=SimpleNamespace(content="", tool_calls=calls or None),
        done=True,
        done_reason=done_reason,
        **done,
    )


def _tool_calls(chunk) -> list[dict]:
    calls = getattr(chunk.message, "tool_calls", None) or []
    return [
        {"name": c.function.name, "arguments": _plain(c.function.arguments)}
        for c in calls
    ]


def _plain(value):
    """Arguments as JSON-ready values (Ollama hands them over as a mapping)."""
    if isinstance(value, dict | str | int | float | bool) or value is None:
        return dict(value) if isinstance(value, dict) else value
    try:
        return dict(value)
    except (TypeError, ValueError):
        return str(value)


def _models(digests: dict[str, str | None]):
    return SimpleNamespace(
        models=[SimpleNamespace(model=m, digest=d) for m, d in digests.items()]
    )


def _since(started: float) -> float:
    return round(time.monotonic() - started, 3)


class RecordingClient:
    """Passes every call to the real client and records the reply."""

    def __init__(self, inner, cassette: Cassette):
        self.inner = inner
        self.cassette = cassette
        self._digests: dict[str, str | None] = {}
        # The recorded seconds of the calls made so far, as a replay of the
        # same entries adds them up (ReplayClient.elapsed).
        self.elapsed = 0.0

    def _keep(self, entry: "Entry") -> None:
        self.cassette.entries.append(entry)
        self.elapsed += entry.took()

    def list(self):
        return self.inner.list()

    def digest(self, model: str) -> str | None:
        if model not in self._digests:
            listed = {m.model: m.digest for m in self.inner.list().models}
            # An untagged name is listed under its default tag.
            self._digests[model] = listed.get(model) or listed.get(f"{model}:latest")
        return self._digests[model]

    def chat(self, *, model, messages, stream, think, options, format=None, tools=None):
        key = request_key(
            model=model, messages=messages, options=options, format=format, tools=tools
        )
        extra = {"format": format} if format is not None else {}
        if tools is not None:
            extra["tools"] = tools
        reply, calls, finished = "", [], False
        seed, started = (options or {}).get("seed"), time.monotonic()
        try:
            for chunk in self.inner.chat(
                model=model,
                messages=messages,
                stream=stream,
                think=think,
                options=options,
                **extra,
            ):
                reply += chunk.message.content or ""
                calls.extend(_tool_calls(chunk))
                if chunk.done:
                    finished = True
                    self._keep(
                        Entry(
                            model=model,
                            digest=self.digest(model),
                            request=key.request,
                            prompt=key.prompt,
                            input=key.input,
                            options=key.options,
                            reply=reply,
                            done_reason=chunk.done_reason,
                            done={
                                f: getattr(chunk, f)
                                for f in DONE_FIELDS
                                if getattr(chunk, f, None) is not None
                            },
                            tool_calls=calls,
                            seed=seed,
                            seconds=_since(started),
                        )
                    )
                yield chunk
        except CALL_ERRORS as e:
            if not finished:
                self._failed(key, e, started, seed)
            raise
        if not finished:  # the reply stopped short: llm.py fails the call
            self._failed(key, ConnectionResetError(), started, seed)

    def _failed(self, key: RequestKey, error, started: float, seed=None) -> None:
        self._keep(
            Entry(
                model=key.model,
                digest=self._known_digest(key.model),
                request=key.request,
                prompt=key.prompt,
                input=key.input,
                options=key.options,
                reply="",
                done_reason=None,
                seed=seed,
                error=_failure(error),
                seconds=_since(started),
            )
        )

    def _known_digest(self, model: str) -> str | None:
        """The digest, or None when the server that just failed can't say."""
        try:
            return self.digest(model)
        except CALL_ERRORS:
            return None

    def embed(self, *, model, input, truncate=True, **kwargs):
        key = embed_key(model=model, input=input, truncate=truncate)
        started = time.monotonic()
        try:
            reply = self.inner.embed(
                model=model, input=input, truncate=truncate, **kwargs
            )
        except CALL_ERRORS as e:
            self._failed(key, e, started)
            raise
        self._keep(
            Entry(
                model=model,
                digest=self.digest(model),
                request=key.request,
                prompt=key.prompt,
                input=key.input,
                options=key.options,
                reply="",
                done_reason=None,
                done={
                    f: getattr(reply, f)
                    for f in DONE_FIELDS
                    if getattr(reply, f, None) is not None
                },
                embeddings=[list(v) for v in reply.embeddings],
            )
        )
        return reply


class ReplayClient:
    """
    Answers from a cassette. The same request made twice gets the recorded
    replies in order. `expect_digests` (model -> digest) refuses entries
    recorded with another model build.
    """

    def __init__(self, cassette: Cassette, *, expect_digests: dict | None = None):
        self.cassette = cassette
        self.expect_digests = expect_digests or {}
        self._used: dict[str, int] = {}
        self.elapsed = 0.0  # what the calls answered so far took when recorded
        if observer := replay_observer.get():
            observer.opened(self)

    @property
    def matched(self) -> int:
        return sum(self._used.values())

    def list(self):
        return _models(self.cassette.digests())

    def clock(self) -> float:
        return self.elapsed

    def chat(self, *, model, messages, stream, think, options, format=None, tools=None):
        entry = self.entry_for(
            model=model, messages=messages, options=options, format=format, tools=tools
        )
        _raise_recorded(entry)
        return _chunks(entry.reply, entry.done_reason, entry.done, entry.tool_calls)

    def embed(self, *, model, input, truncate=True, **kwargs):
        """The recorded vectors; CassetteMiss when the request has none."""
        entry = self._entry(embed_key(model=model, input=input, truncate=truncate))
        _raise_recorded(entry)
        return _embedded(entry)

    def entry_for(self, *, model, messages, options, format=None, tools=None) -> Entry:
        """The recorded entry that answers this request (CassetteMiss if none)."""
        return self._entry(
            request_key(
                model=model,
                messages=messages,
                options=options,
                format=format,
                tools=tools,
            )
        )

    def _entry(self, key: RequestKey) -> Entry:
        model = key.model
        matches = [
            e
            for e in self.cassette.entries
            if e.model == model and e.request == key.request
        ]
        n = self._used.get(key.request, 0)
        if n >= len(matches):
            why = self._why(key, bool(matches))
            if observer := replay_observer.get():
                observer.miss(self, key, why)
            raise CassetteMiss(why)
        entry = matches[n]
        expected = self.expect_digests.get(model)
        unread = entry.error is not None and entry.digest is None
        if expected is not None and entry.digest != expected and not unread:
            raise CassetteMiss(
                f"{model}: recorded with digest {entry.digest}, installed "
                f"{expected}; re-record with a live run"
            )
        self._used[key.request] = n + 1
        self.elapsed += entry.took()
        return entry

    def _why(self, key: RequestKey, seen: bool) -> str:
        if seen:
            return f"{key.model}: the request was made more often than recorded"
        same_model = [e for e in self.cassette.entries if e.model == key.model]
        if not same_model:
            return f"{key.model}: nothing recorded for this model; re-record"
        if any(e.input == key.input and e.prompt != key.prompt for e in same_model):
            what = "the prompt changed"
        elif any(e.prompt == key.prompt and e.input != key.input for e in same_model):
            what = "the input changed (page, document text or repair findings)"
        elif any(e.prompt == key.prompt and e.input == key.input for e in same_model):
            what = "the options, output schema or tools changed"
        else:
            what = "no recorded request matches"
        return f"{key.model}: {what} since the recording; re-record with a live run"


def clock_of(client) -> Callable[[], float]:
    """The clock for code with a deadline: a replay's runs on the recorded
    calls' time, so a question that ran out of time does so again, and a
    reusing client's adds the recorded time of the replies it reused to the
    wall clock, so a reused reply takes the time it took when recorded."""
    if isinstance(client, ReplayClient | ReusingClient):
        return client.clock
    return time.monotonic


class ReusingClient:
    """
    A live client that answers from an earlier recording where it can: a
    request recorded there (the same model, prompt, page and options) gets
    the recorded reply, and any other goes to the model. Both kinds are
    recorded into `recording`, so the run replays on its own later.

    Every live eval answers this way from its own previous recording of the
    same unit (`LiveRecordings`), and an end-to-end run from the vision and
    reasoning evals' recordings too, so it pays only for the requests whose
    key changed. A reply is reused only when it was recorded with the
    installed build of its model: `expect_digests`, or for a model it
    doesn't name the digest the live server lists; when the server can't
    list it, nothing is reused for that model. A recorded failure is never
    reused.
    `reused_seconds` adds up the recorded model time of the reused replies,
    so a document's time stays comparable with a run that read its pages
    itself. See docs/adr/0009-measured-evals.md.
    """

    def __init__(
        self, earlier: Cassette, live: RecordingClient, *, expect_digests=None
    ):
        # A call that failed then is made again.
        answered = Cassette([e for e in earlier.entries if e.error is None])
        self.earlier = ReplayClient(answered, expect_digests=dict(expect_digests or {}))
        self.live = live
        self.reused = 0
        self.reused_seconds = 0.0
        self._started = time.monotonic()

    @property
    def elapsed(self) -> float:
        """The recorded seconds of every call answered so far, reused or
        live, as a replay of the new recording adds them up."""
        return self.earlier.elapsed + self.live.elapsed

    def clock(self) -> float:
        """Wall time since the client started, plus the recorded time of the
        replies it reused: a reused reply takes as long as it did live."""
        return time.monotonic() - self._started + self.earlier.elapsed

    def list(self):
        return self.live.list()

    def _build_known(self, model: str) -> bool:
        """
        Whether a recorded reply of `model` can be checked against its
        installed build: one the caller named in expect_digests, or one the
        live server lists. A model listed without a digest (a hosted one)
        is reused by name and request alone, as a replay does; one that
        can't be listed is never reused.
        """
        expected = self.earlier.expect_digests
        if model in expected:
            return True
        try:
            listed = {m.model: m.digest for m in self.live.list().models}
        except CALL_ERRORS:
            return False
        for name in (model, f"{model}:latest"):
            if name in listed:
                expected[model] = listed[name]
                return True
        return False

    def chat(self, *, model, messages, stream, think, options, format=None, tools=None):
        try:
            if not self._build_known(model):
                raise CassetteMiss(f"{model}: the installed build is unknown")
            entry = self.earlier.entry_for(
                model=model,
                messages=messages,
                options=options,
                format=format,
                tools=tools,
            )
        except CassetteMiss:
            return self.live.chat(
                model=model,
                messages=messages,
                stream=stream,
                think=think,
                options=options,
                format=format,
                tools=tools,
            )
        self.live.cassette.entries.append(entry)
        self.reused += 1
        self.reused_seconds += entry.done.get("total_duration", 0) / 1e9
        return _chunks(entry.reply, entry.done_reason, entry.done, entry.tool_calls)

    def embed(self, *, model, input, truncate=True, **kwargs):
        try:
            if not self._build_known(model):
                raise CassetteMiss(f"{model}: the installed build is unknown")
            entry = self.earlier._entry(
                embed_key(model=model, input=input, truncate=truncate)
            )
        except CassetteMiss:
            return self.live.embed(model=model, input=input, truncate=truncate,
                                   **kwargs)  # fmt: skip
        self.live.cassette.entries.append(entry)
        self.reused += 1
        return _embedded(entry)


def earlier_at(path: Path) -> Cassette | None:
    """The recording a previous live run left at `path`, or None. Load it
    before the run writes its own recording there."""
    return Cassette.load(path) if path.exists() else None


def recording_client(live, cassette: Cassette, earlier: Cassette | None, *,
                expect_digests=None) -> "RecordingClient | ReusingClient":  # fmt: skip
    """
    A live eval's client for one unit: it records every reply into
    `cassette`, and when an `earlier` recording is given it answers from it
    each request recorded there with the installed build (ReusingClient).
    """
    recording = RecordingClient(live, cassette)
    if earlier is None:
        return recording
    return ReusingClient(earlier, recording, expect_digests=expect_digests)


def calls_of(client) -> dict:
    """A live unit's model calls: {"live": sent to the model, "reused":
    answered from an earlier recording}. A failed call counts as live."""
    if isinstance(client, ReusingClient):
        made = len(client.live.cassette.entries)
        return {"live": made - client.reused, "reused": client.reused}
    return {"live": len(client.cassette.entries), "reused": 0}


def total_calls(calls) -> dict | None:
    """The calls of several units added up; None when none counted them (a
    replay)."""
    counted = [c for c in calls if c]
    if not counted:
        return None
    return {k: sum(c.get(k, 0) for c in counted) for k in ("live", "reused")}


def calls_sentence(calls: dict | None, fresh: bool = False) -> str | None:
    """The report's line on a live run's model calls; None for a replay."""
    if calls is None:
        return None
    if fresh:
        return f"Model calls: {calls['live']} live; a cold pass (nothing reused)."
    return (
        f"Model calls: {calls['live']} live, {calls['reused']} reused (answered "
        "from an earlier recording of the same request with the same model "
        "build)."
    )


class LiveRecordings:
    """
    A live eval's recordings, one cassette per unit, at the unit's own
    cassette path. Each unit's client reuses what the previous live run
    recorded at that path (loaded before this run overwrites it), unless the
    run is `fresh`, and records every reply, reused or live, so the new
    cassette replays on its own. See docs/adr/0009-measured-evals.md.
    """

    def __init__(self, live, *, fresh: bool = False, expect_digests=None):
        self.live = live
        self.fresh = fresh
        self.expect_digests = dict(expect_digests or {})
        self._cassettes: dict[Path, Cassette] = {}
        self._clients: dict[Path, object] = {}

    def client(self, path: Path):
        """The unit's live client; its recording will go to `path`."""
        earlier = None if self.fresh else earlier_at(path)
        self._cassettes[path] = Cassette()
        self._clients[path] = recording_client(
            self.live,
            self._cassettes[path],
            earlier,
            expect_digests=self.expect_digests,
        )
        return self._clients[path]

    def save(self, path: Path) -> None:
        self._cassettes[path].save(path)

    def calls(self, path: Path) -> dict:
        return calls_of(self._clients[path])
