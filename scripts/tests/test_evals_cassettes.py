"""
Cassettes (evals/cassettes.py): model replies recorded through llm.chat
and replayed without Ollama, keyed by the whole request, with a miss that
says what changed.
"""

import httpx
import ollama
import pytest

import llm
from evals.cassettes import (
    Cassette,
    CassetteMiss,
    RecordingClient,
    ReplayClient,
    ReusingClient,
    clock_of,
    request_key,
)

MODEL = llm.PRIMARY_MODEL
OPTIONS = {"temperature": 0, "num_predict": 10}


def messages(system="Read the page.", user="Page one.", image=b"\x89PNG..."):
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user, "images": [image]},
    ]


def ask(client, msgs, options=OPTIONS, format=None):
    stream = client.chat(model=MODEL, messages=msgs, stream=True, think=False,
                         options=options, format=format)  # fmt: skip
    return "".join(c.message.content or "" for c in stream)


@pytest.fixture
def recorded(model_client) -> Cassette:
    """One request recorded from the fake model."""
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [("the page", "stop", {"eval_count": 3})]
    cassette = Cassette()
    assert ask(RecordingClient(model_client, cassette), messages()) == "the page"
    return cassette


# -------------------------------------------------------------------
# Keys
# -------------------------------------------------------------------
def test_the_key_hashes_images_and_is_stable():
    a = request_key(model=MODEL, messages=messages(), options=OPTIONS)
    b = request_key(model=MODEL, messages=messages(), options=dict(OPTIONS))
    assert a == b
    other = request_key(model=MODEL, messages=messages(image=b"other"), options=OPTIONS)
    assert other.request != a.request and other.input != a.input
    assert other.prompt == a.prompt


def test_the_prompt_is_the_system_text():
    a = request_key(model=MODEL, messages=messages(), options=OPTIONS)
    b = request_key(model=MODEL, messages=messages(system="Changed."), options=OPTIONS)
    assert (b.prompt != a.prompt, b.input == a.input) == (True, True)


# -------------------------------------------------------------------
# Record and replay
# -------------------------------------------------------------------
def test_a_recording_keeps_the_reply_digest_and_counts(recorded):
    (entry,) = recorded.entries
    assert (entry.model, entry.digest, entry.reply) == (MODEL, "sha256:abc", "the page")
    assert entry.done_reason == "stop"
    assert entry.done == {"eval_count": 3}


def test_a_recording_keeps_the_seed_the_request_sent(model_client):
    model_client.replies[MODEL] = ["the page"]
    cassette = Cassette()
    ask(RecordingClient(model_client, cassette), messages(), {**OPTIONS, "seed": 0})
    assert cassette.entries[0].seed == 0


def test_llm_chat_sends_and_records_seed_zero(model_client, monkeypatch):
    model_client.replies[MODEL] = ["ok"]
    cassette = Cassette()
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))
    llm.chat(messages(), max_tokens=10)
    assert model_client.calls[0]["options"]["seed"] == 0
    assert cassette.entries[0].seed == 0


def test_replay_answers_without_the_model(recorded, model_client):
    calls = len(model_client.calls)
    assert ask(ReplayClient(recorded), messages()) == "the page"
    assert len(model_client.calls) == calls


def test_llm_chat_records_and_replays_the_same(model_client, monkeypatch):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = ["the page"]
    cassette = Cassette()
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))
    assert llm.chat(messages(), max_tokens=10) == "the page"

    monkeypatch.setattr(llm, "_client", ReplayClient(cassette))
    monkeypatch.setattr(llm, "_digests", {})
    assert llm.chat(messages(), max_tokens=10) == "the page"
    assert llm.model_digest(MODEL) == "sha256:abc"
    assert len(model_client.calls) == 1


def test_a_cassette_survives_saving_and_loading(recorded, tmp_path):
    path = tmp_path / "m" / "d01.json"
    recorded.save(path)
    assert Cassette.load(path) == recorded


def test_a_cassette_of_another_version_is_refused(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"version": 99, "entries": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="version"):
        Cassette.load(path)


# -------------------------------------------------------------------
# Misses
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"msgs": messages(system="A new prompt.")}, "the prompt changed"),
        ({"msgs": messages(image=b"another page")}, "the input changed"),
        (
            {"options": {**OPTIONS, "num_predict": 20}},
            "options, output schema or tools",
        ),
        ({"format": {"type": "object"}}, "options, output schema or tools"),
    ],
)
def test_a_miss_says_what_changed(recorded, change, why):
    replay = ReplayClient(recorded)
    with pytest.raises(CassetteMiss, match=why) as e:
        ask(
            replay,
            change.get("msgs", messages()),
            options=change.get("options", OPTIONS),
            format=change.get("format"),
        )
    assert "re-record" in str(e.value)


def test_a_request_repeated_more_than_recorded_misses(recorded):
    replay = ReplayClient(recorded)
    ask(replay, messages())
    with pytest.raises(CassetteMiss, match="more often than recorded"):
        ask(replay, messages())


def test_another_model_build_is_refused(recorded):
    replay = ReplayClient(recorded, expect_digests={MODEL: "sha256:new"})
    with pytest.raises(CassetteMiss, match="digest"):
        ask(replay, messages())


def test_a_miss_is_not_a_model_error_so_llm_raises_it(recorded, monkeypatch):
    monkeypatch.setattr(llm, "_client", ReplayClient(recorded))
    with pytest.raises(CassetteMiss):
        llm.chat(messages(system="Changed."), max_tokens=10)


# -------------------------------------------------------------------
# Tool turns
# -------------------------------------------------------------------
TOOL_SPECS = [{"type": "function", "function": {"name": "get_lines", "parameters": {}}}]


def test_the_tools_offered_are_part_of_the_key():
    plain = request_key(model=MODEL, messages=messages(), options=OPTIONS)
    offered = request_key(
        model=MODEL, messages=messages(), options=OPTIONS, tools=TOOL_SPECS
    )
    assert plain.request != offered.request and plain.options != offered.options
    assert plain.prompt == offered.prompt and plain.input == offered.input


def test_a_key_without_tools_is_unchanged_by_the_tools_option():
    # Cassettes recorded before tools existed still match a call without them.
    assert request_key(model=MODEL, messages=messages(), options=OPTIONS) == (
        request_key(model=MODEL, messages=messages(), options=OPTIONS, tools=None)
    )


def test_a_tool_turn_is_recorded_and_replayed_with_its_calls(model_client, monkeypatch):
    from conftest import ToolReply

    model_client.digests[MODEL] = "sha256:abc"
    call = ("get_lines", {"page": 1, "first": 2, "last": 3})
    model_client.replies[MODEL] = [ToolReply(call, fields={"eval_count": 7})]
    cassette = Cassette()
    msgs = [{"role": "user", "content": "check line 2"}]
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))
    live = llm.chat_with_tools(msgs, tools=TOOL_SPECS, max_tokens=10)
    (entry,) = cassette.entries
    assert entry.tool_calls == [{"name": "get_lines", "arguments": call[1]}]
    assert model_client.calls[0]["tools"] == TOOL_SPECS

    monkeypatch.setattr(llm, "_client", ReplayClient(cassette))
    replayed = llm.chat_with_tools(msgs, tools=TOOL_SPECS, max_tokens=10)
    assert replayed.tool_calls == live.tool_calls == (llm.ToolCall(*call),)
    assert replayed.completion_tokens == 7
    assert len(model_client.calls) == 1


def test_a_tool_cassette_survives_saving_and_loading(model_client, tmp_path):
    from conftest import ToolReply

    model_client.replies[MODEL] = [ToolReply(("get_lines", {"page": 1}))]
    cassette = Cassette()
    client = RecordingClient(model_client, cassette)
    list(client.chat(model=MODEL, messages=messages(), stream=True, think=False,
                     options=OPTIONS, tools=TOOL_SPECS))  # fmt: skip
    cassette.save(tmp_path / "c.json")
    assert Cassette.load(tmp_path / "c.json").entries == cassette.entries


def test_changed_tools_are_a_miss_that_says_so(recorded):
    replay = ReplayClient(recorded)
    with pytest.raises(CassetteMiss, match="tools changed"):
        list(replay.chat(model=MODEL, messages=messages(), stream=True, think=False,
                         options=OPTIONS, tools=TOOL_SPECS))  # fmt: skip


# -------------------------------------------------------------------
# Calls that failed
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("Page one. took too long"),
        ConnectionError("Page one."),
        ollama.ResponseError("Page one.", 500),
        ollama.ResponseError("Page one.", 400),
    ],
)
def test_a_failed_call_fails_again_in_a_replay(error, model_client, tmp_path):
    """A repair that timed out is part of the run: the replay needs it too."""
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [error, "the page"]
    client = RecordingClient(model_client, Cassette())
    with pytest.raises(type(error)):
        ask(client, messages())
    assert ask(client, messages()) == "the page"
    client.cassette.save(tmp_path / "c.json")
    assert "took too long" not in (tmp_path / "c.json").read_text(encoding="utf-8")
    loaded = Cassette.load(tmp_path / "c.json")
    assert [e.error is None for e in loaded.entries] == [False, True]

    replay = ReplayClient(loaded, expect_digests={MODEL: "sha256:abc"})
    with pytest.raises(llm.MODEL_ERRORS) as again:
        ask(replay, messages())
    assert llm.is_outage(again.value) == llm.is_outage(error)
    assert ask(replay, messages()) == "the page"


def test_a_failure_is_recorded_when_the_server_cannot_name_the_build(model_client):
    model_client.replies[MODEL] = [httpx.ConnectError("refused")]
    model_client.list_error = ConnectionError("refused")
    client = RecordingClient(model_client, Cassette())
    with pytest.raises(httpx.ConnectError):
        ask(client, messages())
    replay = ReplayClient(client.cassette, expect_digests={MODEL: "sha256:abc"})
    with pytest.raises(ConnectionError):
        ask(replay, messages())


def test_a_failed_embedding_fails_again_in_a_replay(model_client):
    model_client.embeddings = [httpx.ReadTimeout("slow")]
    client = RecordingClient(model_client, Cassette())
    with pytest.raises(httpx.ReadTimeout):
        client.embed(model="e", input=["a"], truncate=True)
    with pytest.raises(ConnectionError):
        ReplayClient(client.cassette).embed(model="e", input=["a"], truncate=True)


def test_a_recorded_failure_is_never_reused_by_a_live_run(model_client):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [httpx.ReadTimeout("slow"), "the page"]
    earlier = RecordingClient(model_client, Cassette())
    with pytest.raises(httpx.ReadTimeout):
        ask(earlier, messages())
    reusing = ReusingClient(
        earlier.cassette, RecordingClient(model_client, Cassette()),
        expect_digests={MODEL: "sha256:abc"},
    )  # fmt: skip
    assert ask(reusing, messages()) == "the page"


def test_a_replays_clock_runs_on_the_recorded_time(recorded):
    (entry,) = recorded.entries
    entry = entry.__class__(**{**entry.__dict__, "seconds": 250.0})
    replay = ReplayClient(Cassette([entry]))
    clock = clock_of(replay)
    assert clock() == 0.0
    ask(replay, messages())
    assert clock() == 250.0


def test_an_entry_recorded_before_the_time_was_kept_is_stored_as_it_was(recorded):
    (entry,) = recorded.entries
    old = {k: v for k, v in entry.as_dict().items() if k != "seconds"}
    assert entry.__class__(**old).as_dict() == old
    assert "error" not in old


# -------------------------------------------------------------------
# Reusing an earlier recording
# -------------------------------------------------------------------
def test_a_reusing_client_answers_recorded_requests_and_records_both(model_client):
    from evals.cassettes import ReusingClient

    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [("the page", "stop", {"total_duration": 4e9})]
    earlier = Cassette()
    ask(RecordingClient(model_client, earlier), messages())

    model_client.replies[MODEL] = ["the parse"]
    now = Cassette()
    client = ReusingClient(earlier, RecordingClient(model_client, now))
    calls = len(model_client.calls)
    assert ask(client, messages()) == "the page"  # from the recording
    assert ask(client, messages(user="Parse it.", image=b"")) == "the parse"
    assert len(model_client.calls) - calls == 1  # only the new request
    assert [e.reply for e in now.entries] == ["the page", "the parse"]
    assert (client.reused, client.reused_seconds) == (1, 4.0)
    # The new recording replays on its own.
    replay = ReplayClient(now)
    assert ask(replay, messages()) == "the page"


def test_a_reusing_client_asks_the_model_when_the_build_differs(recorded, model_client):
    from evals.cassettes import ReusingClient

    model_client.replies[MODEL] = ["read again"]
    client = ReusingClient(
        recorded,
        RecordingClient(model_client, Cassette()),
        expect_digests={MODEL: "sha256:other"},
    )
    assert ask(client, messages()) == "read again"
    assert client.reused == 0


def test_a_reusing_client_checks_a_model_it_was_not_told_of_against_the_server(
    recorded, model_client
):
    # sha256:abc recorded, and the server lists another build of the model.
    model_client.digests[MODEL] = "sha256:other"
    model_client.replies[MODEL] = ["read again"]
    client = ReusingClient(recorded, RecordingClient(model_client, Cassette()))
    assert ask(client, messages()) == "read again"
    assert client.reused == 0


def test_nothing_is_reused_when_the_installed_build_cant_be_read(
    recorded, model_client
):
    model_client.list_error = httpx.ConnectError("down")
    model_client.replies[MODEL] = ["read again"]
    client = ReusingClient(recorded, RecordingClient(model_client, Cassette()))
    calls = len(model_client.calls)
    with pytest.raises(httpx.ConnectError):  # the server it went to is down
        ask(client, messages())
    assert len(model_client.calls) == calls + 1
    assert client.reused == 0


# -------------------------------------------------------------------
# Every live eval's recordings (LiveRecordings)
# -------------------------------------------------------------------
def _live(model_client, *, fresh=False, expect=None):
    from evals.cassettes import LiveRecordings

    return LiveRecordings(model_client, fresh=fresh, expect_digests=expect)


def test_a_unit_reuses_its_earlier_recording_and_records_every_reply(
    recorded, model_client, tmp_path
):
    path = tmp_path / "unit.json"
    recorded.save(path)
    model_client.replies[MODEL] = ["the parse"]
    live = _live(model_client, expect={MODEL: "sha256:abc"})
    client = live.client(path)
    calls = len(model_client.calls)
    assert ask(client, messages()) == "the page"  # reused
    assert ask(client, messages(user="Parse it.", image=b"")) == "the parse"
    assert len(model_client.calls) - calls == 1
    assert live.calls(path) == {"live": 1, "reused": 1}
    live.save(path)
    # The new recording holds both and replays on its own.
    replay = ReplayClient(Cassette.load(path))
    assert ask(replay, messages()) == "the page"
    assert ask(replay, messages(user="Parse it.", image=b"")) == "the parse"


def test_a_changed_request_goes_to_the_model(recorded, model_client, tmp_path):
    path = tmp_path / "unit.json"
    recorded.save(path)
    model_client.replies[MODEL] = ["new prompt's reply"]
    live = _live(model_client, expect={MODEL: "sha256:abc"})
    client = live.client(path)
    assert ask(client, messages(system="Read it.")) == "new prompt's reply"
    assert live.calls(path) == {"live": 1, "reused": 0}


def test_a_fresh_run_reuses_nothing(recorded, model_client, tmp_path):
    path = tmp_path / "unit.json"
    recorded.save(path)
    model_client.replies[MODEL] = ["read again"]
    live = _live(model_client, fresh=True, expect={MODEL: "sha256:abc"})
    assert ask(live.client(path), messages()) == "read again"
    assert live.calls(path) == {"live": 1, "reused": 0}


def test_a_unit_never_reuses_a_recorded_failure(model_client, tmp_path):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [httpx.ReadTimeout("slow"), "the page"]
    earlier = RecordingClient(model_client, Cassette())
    with pytest.raises(httpx.ReadTimeout):
        ask(earlier, messages())
    path = tmp_path / "unit.json"
    earlier.cassette.save(path)
    live = _live(model_client, expect={MODEL: "sha256:abc"})
    assert ask(live.client(path), messages()) == "the page"
    assert live.calls(path) == {"live": 1, "reused": 0}


def test_a_unit_doesnt_reuse_a_reply_of_another_build(recorded, model_client, tmp_path):
    path = tmp_path / "unit.json"
    recorded.save(path)
    model_client.replies[MODEL] = ["read again"]
    live = _live(model_client, expect={MODEL: "sha256:other"})
    assert ask(live.client(path), messages()) == "read again"
    assert live.calls(path) == {"live": 1, "reused": 0}


def test_a_unit_without_an_earlier_recording_records_alone(model_client, tmp_path):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = ["the page"]
    path = tmp_path / "unit.json"
    live = _live(model_client)
    assert isinstance(live.client(path), RecordingClient)
    assert live.calls(path) == {"live": 0, "reused": 0}


def test_the_calls_add_up_and_are_said_in_the_report():
    from evals.cassettes import calls_sentence, total_calls

    total = total_calls([{"live": 1, "reused": 2}, None, {"live": 3, "reused": 0}])
    assert total == {"live": 4, "reused": 2}
    assert total_calls([None, None]) is None
    assert calls_sentence(None) is None
    assert "4 live, 2 reused" in calls_sentence(total)
    assert "a cold pass" in calls_sentence({"live": 4, "reused": 0}, fresh=True)


# -------------------------------------------------------------------
# Recorded model time (`elapsed`)
# -------------------------------------------------------------------
def test_a_recording_and_its_replay_add_up_the_same_model_time(model_client):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.replies[MODEL] = [
        ("one", "stop", {"total_duration": 2e9}),
        httpx.ReadTimeout("slow"),
    ]
    recording = RecordingClient(model_client, Cassette())
    ask(recording, messages())
    with pytest.raises(httpx.ReadTimeout):
        ask(recording, messages(user="two"))
    assert recording.elapsed == sum(e.took() for e in recording.cassette.entries)
    replay = ReplayClient(recording.cassette)
    ask(replay, messages())
    with pytest.raises(ConnectionError):
        ask(replay, messages(user="two"))
    assert replay.elapsed == recording.elapsed


def test_a_reusing_clients_model_time_is_its_reused_and_live_calls(
    recorded, model_client
):
    (entry,) = recorded.entries
    earlier = Cassette([entry.__class__(**{**entry.__dict__, "seconds": 30.0})])
    model_client.replies[MODEL] = ["the parse"]
    client = ReusingClient(earlier, RecordingClient(model_client, Cassette()))
    ask(client, messages())
    ask(client, messages(user="Parse it.", image=b""))
    live_seconds = client.live.cassette.entries[1].took()
    assert client.elapsed == pytest.approx(30.0 + live_seconds)
    assert client.clock() >= 30.0
    assert clock_of(client) == client.clock


def test_a_model_listed_without_a_digest_is_reused_by_request_alone(
    recorded, model_client
):
    # A hosted model: listed, with no weight digest (providers.py).
    model_client.digests[MODEL] = None
    client = ReusingClient(recorded, RecordingClient(model_client, Cassette()))
    assert ask(client, messages()) == "the page"
    assert client.reused == 1


def test_a_model_the_server_doesnt_list_is_not_reused(recorded, model_client):
    model_client.digests.clear()
    model_client.digests["another-model"] = "sha256:abc"
    model_client.replies[MODEL] = ["read again"]
    client = ReusingClient(recorded, RecordingClient(model_client, Cassette()))
    assert ask(client, messages()) == "read again"
    assert client.reused == 0
