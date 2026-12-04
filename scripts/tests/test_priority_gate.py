"""
llm.py's priority gate: while a question is answered, a call outside it
waits before it starts; a call already running is never interrupted; the
question's own calls go straight through.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

import threading
import time
from types import SimpleNamespace

import llm
from conftest import ToolReply

PRIMARY = llm.PRIMARY_MODEL


def test_a_call_outside_a_question_waits_until_the_question_ends(model_client):
    model_client.replies[PRIMARY] = ["question", "document"]
    order = []
    entered = threading.Event()
    release = threading.Event()

    def ask():
        with llm.question_priority():
            entered.set()
            release.wait(5)
            order.append(llm.chat([{"role": "user", "content": "q"}], max_tokens=8))

    def worker():
        entered.wait(5)
        order.append(llm.chat([{"role": "user", "content": "d"}], max_tokens=8))

    threads = [threading.Thread(target=ask), threading.Thread(target=worker)]
    for t in threads:
        t.start()
    time.sleep(0.2)
    assert order == [], "the worker's call started while the question held the gate"
    release.set()
    for t in threads:
        t.join(5)
    assert order == ["question", "document"]
    assert llm.PRIORITY.waiting == 0


def test_a_running_call_is_not_interrupted_by_a_question(model_client):
    started, finish = threading.Event(), threading.Event()

    class Slow:
        """A streamed reply that holds its only chunk until told to finish."""

        def __iter__(self):
            started.set()
            finish.wait(5)
            message = SimpleNamespace(content="page", tool_calls=None)
            yield SimpleNamespace(message=message, done=True, done_reason="stop")

    original = model_client.chat
    model_client.chat = lambda **kw: (model_client.calls.append(kw), Slow())[1]
    out = []
    t = threading.Thread(
        target=lambda: out.append(
            llm.chat([{"role": "user", "content": "d"}], max_tokens=8)
        )
    )
    t.start()
    started.wait(5)
    with llm.question_priority():
        finish.set()  # the question arrives while the call runs; it ends normally
        t.join(5)
    model_client.chat = original
    assert out == ["page"]


def test_a_fallback_waits_for_a_question_that_came_while_the_primary_ran(
    model_client,
):
    started, fail_now = threading.Event(), threading.Event()
    fallback_started = threading.Event()

    class Failing:
        """The primary's streamed reply: it fails once told to."""

        def __iter__(self):
            started.set()
            fail_now.wait(5)
            raise ConnectionError("connection reset")
            yield  # a generator

    original = model_client.chat

    def chat(**kw):
        if kw["model"] == PRIMARY:
            model_client.calls.append(kw)
            return Failing()
        fallback_started.set()
        return original(**kw)

    model_client.chat = chat
    model_client.replies[llm.FALLBACK_MODEL] = ["from the fallback"]
    out = []
    t = threading.Thread(
        target=lambda: out.append(
            llm.chat([{"role": "user", "content": "d"}], max_tokens=8)
        )
    )
    t.start()
    started.wait(5)
    with llm.question_priority():
        fail_now.set()  # the primary fails while the question holds the gate
        assert not fallback_started.wait(0.3), "the fallback started first"
    t.join(5)
    model_client.chat = original
    assert out == ["from the fallback"]


def test_the_questions_own_tool_turns_pass_the_gate(model_client):
    model_client.replies[PRIMARY] = [ToolReply(("get_lines", {"page": 1})), "done"]
    spec = [{"type": "function", "function": {"name": "get_lines", "parameters": {}}}]
    with llm.question_priority():
        first = llm.chat_with_tools(
            [{"role": "user", "content": "q"}], tools=spec, max_tokens=8
        )
        second = llm.chat_with_tools(
            [{"role": "user", "content": "q"}], tools=spec, max_tokens=8
        )
    assert first.tool_calls[0].name == "get_lines" and second.content == "done"


def test_the_gate_is_released_when_a_question_raises():
    try:
        with llm.question_priority():
            raise RuntimeError("model gone")
    except RuntimeError:
        pass
    assert llm.PRIORITY.waiting == 0
    assert llm.PRIORITY.wait_turn(timeout=0.1)


def test_with_no_question_waiting_a_call_does_not_wait(model_client):
    model_client.replies[PRIMARY] = ["x"]
    started = time.monotonic()
    llm.chat([{"role": "user", "content": "d"}], max_tokens=8)
    assert time.monotonic() - started < 2
