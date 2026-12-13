"""
A stop cuts off the model call in flight (llm.stop_on): no call starts once
the run's stop event is set, a streamed reply stops at its next chunk and
its stream is closed, and the cut-off call is no model failure: no breaker
count, no fallback, no recorded call, no cassette entry. See
docs/adr/0006-durable-traceable-runs.md.
"""

import threading
from types import SimpleNamespace

import pytest

import llm
import model_health
from evals.cassettes import Cassette, RecordingClient

MESSAGES = [{"role": "user", "content": "Transcribe this page."}]


@pytest.fixture
def recorded(monkeypatch) -> list:
    calls = []
    monkeypatch.setattr(llm, "record_model_call", calls.append)
    return calls


def chunk(text, done=False):
    return SimpleNamespace(
        message=SimpleNamespace(content=text, tool_calls=None),
        done=done,
        done_reason="stop" if done else None,
    )


class StoppedMidReply:
    """A streamed reply that sets `event` after its first chunk, as a stop
    arriving while the model writes; notes whether the stream was closed."""

    def __init__(self, event):
        self.event, self.closed, self.sent = event, False, 0

    def __call__(self, **kw):
        def stream():
            try:
                for i in range(100):
                    self.sent += 1
                    if i == 1:
                        self.event.set()
                    yield chunk("word ", done=(i == 99))
            finally:
                self.closed = True

        return stream()


def test_a_stop_while_the_model_writes_cuts_the_reply_off(
    model_client, recorded, monkeypatch
):
    event = threading.Event()
    reply = StoppedMidReply(event)
    monkeypatch.setattr(model_client, "chat", reply)

    with llm.stop_on(event), pytest.raises(llm.CallStopped):
        llm.chat(MESSAGES, max_tokens=100)

    assert reply.closed  # the connection is dropped, not read to the end
    assert reply.sent < 5
    # No model failure: nothing recorded, no breaker count, no fallback.
    assert recorded == []
    for model in (llm.PRIMARY_MODEL, llm.FALLBACK_MODEL):
        breaker = model_health.snapshot()["models"].get(model, {})
        assert breaker.get("consecutive_failures", 0) == 0
    assert model_health.allow(llm.PRIMARY_MODEL, "primary")


def test_a_stop_is_no_exception_a_caller_takes_for_a_failure():
    assert not issubclass(llm.CallStopped, Exception)


@pytest.mark.parametrize(
    "call",
    [
        lambda: llm.chat(MESSAGES, max_tokens=10),
        lambda: llm.chat_with_tools(MESSAGES, tools=[], max_tokens=10),
        lambda: llm.embed(["a text"]),
    ],
    ids=["chat", "chat_with_tools", "embed"],
)
def test_no_call_starts_once_the_run_was_stopped(model_client, recorded, call):
    event = threading.Event()
    event.set()

    with llm.stop_on(event), pytest.raises(llm.CallStopped):
        call()

    assert model_client.calls == []
    assert model_client.embed_calls == []
    assert recorded == []


def test_a_stop_after_the_primary_failed_tries_no_fallback(
    model_client, recorded, monkeypatch
):
    event = threading.Event()
    model_client.replies[llm.PRIMARY_MODEL] = [ConnectionError("down")]
    chat = model_client.chat

    def stop_and_fail(**kw):
        event.set()  # the stop arrives while the primary fails
        return chat(**kw)

    monkeypatch.setattr(model_client, "chat", stop_and_fail)

    with llm.stop_on(event), pytest.raises(llm.CallStopped):
        llm.chat(MESSAGES, max_tokens=10)

    assert [c["model"] for c in model_client.calls] == [llm.PRIMARY_MODEL]
    # The primary's own failure is real, and recorded as one.
    assert [(c.model, c.status) for c in recorded] == [(llm.PRIMARY_MODEL, "failed")]


def test_calls_outside_the_stopped_context_go_ahead(model_client):
    event = threading.Event()
    event.set()
    model_client.replies[llm.PRIMARY_MODEL] = ["one", "two"]

    with llm.stop_on(threading.Event()):
        assert llm.chat(MESSAGES, max_tokens=10) == "one"  # not stopped
    with llm.stop_on(event):
        pass
    # Once the run's context is left, its stop no longer applies; a question
    # answered meanwhile runs in its own context and never sees it.
    assert llm.chat(MESSAGES, max_tokens=10) == "two"


def test_a_recording_client_records_no_cut_off_reply(model_client, monkeypatch):
    event = threading.Event()
    reply = StoppedMidReply(event)
    monkeypatch.setattr(model_client, "chat", reply)
    cassette = Cassette()
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))

    with llm.stop_on(event), pytest.raises(llm.CallStopped):
        llm.chat(MESSAGES, max_tokens=100)

    assert reply.closed
    assert cassette.entries == []  # a replay never meets a half reply
