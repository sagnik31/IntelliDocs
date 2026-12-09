"""llm.chat: the primary model, the fallback, token caps and stop markers."""

import importlib.util
import sys
from types import SimpleNamespace

import httpx
import ollama
import pytest

import llm
import model_health

MESSAGES = [{"role": "user", "content": "Transcribe this page."}]


def models_called(client):
    return [call["model"] for call in client.calls]


def test_returns_the_primary_reply_without_calling_the_fallback(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["Haemoglobin 13.2 g/dL"]

    assert llm.chat(MESSAGES, max_tokens=100) == "Haemoglobin 13.2 g/dL"
    assert models_called(model_client) == [llm.PRIMARY_MODEL]


def test_a_reply_is_never_printed(model_client, capsys):
    # Replies hold patient data; nothing goes to the console.
    model_client.replies[llm.PRIMARY_MODEL] = ["Haemoglobin 13.2 g/dL " + "[[END]]"]

    llm.chat([{"role": "user", "content": "x"}], max_tokens=10, stop_marker="[[END]]")

    assert capsys.readouterr() == ("", "")


def test_there_is_no_verbose_option(model_client):
    with pytest.raises(TypeError):
        llm.chat([], max_tokens=10, verbose=True)


def test_calls_are_deterministic_streamed_and_capped(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["ok"]

    llm.chat(MESSAGES, max_tokens=123)

    call = model_client.calls[0]
    assert call["messages"] == MESSAGES
    assert call["stream"] is True
    assert call["think"] is False
    assert call["options"] == {
        "temperature": 0,
        "presence_penalty": 0,
        "seed": 0,
        "num_ctx": llm.NUM_CTX,
        "num_predict": 123,
    }


@pytest.mark.parametrize(
    "error",
    [
        ollama.ResponseError("model not found", 404),
        ConnectionError("connection refused"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),  # a streamed call, server down
        httpx.RemoteProtocolError("server disconnected"),
    ],
    ids=["response-error", "connection-error", "timeout", "refused", "dropped"],
)
def test_falls_back_when_the_primary_fails(model_client, error):
    model_client.replies[llm.PRIMARY_MODEL] = [error]
    model_client.replies[llm.FALLBACK_MODEL] = ["from the fallback"]

    assert llm.chat(MESSAGES, max_tokens=100) == "from the fallback"
    assert models_called(model_client) == [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]


def test_falls_back_when_the_primary_hits_the_token_cap(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [("cut off mid-sent", "length")]
    model_client.replies[llm.FALLBACK_MODEL] = ["complete reply"]

    assert llm.chat(MESSAGES, max_tokens=100) == "complete reply"
    assert model_client.calls[1]["messages"] == MESSAGES


def test_capped_output_is_never_returned(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [("cut off", "length")]
    model_client.replies[llm.FALLBACK_MODEL] = [("also cut off", "length")]

    with pytest.raises(llm.ModelOutputError, match="100-token cap"):
        llm.chat(MESSAGES, max_tokens=100)


def test_error_names_each_model_and_why_it_failed(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [("cut off", "length")]
    model_client.replies[llm.FALLBACK_MODEL] = [ConnectionError("refused")]

    with pytest.raises(llm.ModelOutputError) as excinfo:
        llm.chat(MESSAGES, max_tokens=50)

    message = str(excinfo.value)
    assert f"{llm.PRIMARY_MODEL}: output hit the 50-token cap" in message
    assert f"{llm.FALLBACK_MODEL}: refused" in message


@pytest.mark.parametrize(
    "primary, fallback, capped",
    [
        (("cut off", "length"), ("also cut off", "length"), True),
        (("cut off", "length"), ConnectionError("refused"), True),
        (ConnectionError("refused"), ("cut off", "length"), True),
        (ConnectionError("refused"), ConnectionError("refused"), False),
    ],
    ids=["both-capped", "capped-then-down", "down-then-capped", "both-down"],
)
def test_a_cap_is_told_apart_from_every_model_being_down(
    model_client, primary, fallback, capped
):
    model_client.replies[llm.PRIMARY_MODEL] = [primary]
    model_client.replies[llm.FALLBACK_MODEL] = [fallback]

    with pytest.raises(llm.ModelOutputError) as excinfo:
        llm.chat(MESSAGES, max_tokens=50)

    assert isinstance(excinfo.value, llm.OutputCappedError) is capped


def test_a_capped_fallback_only_call_is_a_cap(model_client):
    model_client.replies[llm.FALLBACK_MODEL] = [("cut off", "length")]

    with pytest.raises(llm.OutputCappedError):
        llm.chat(MESSAGES, max_tokens=50, model_role="fallback")


def test_other_exceptions_are_not_swallowed(model_client):
    # Only model and transport errors trigger the fallback; a bug in the
    # request (or anything else) surfaces at once.
    model_client.replies[llm.PRIMARY_MODEL] = [ValueError("bad request")]

    with pytest.raises(ValueError, match="bad request"):
        llm.chat(MESSAGES, max_tokens=100)
    assert models_called(model_client) == [llm.PRIMARY_MODEL]


def test_stop_marker_ends_the_reply_and_counts_as_complete(model_client):
    # The model would have run on to the cap, but the marker came first.
    model_client.replies[llm.PRIMARY_MODEL] = [
        ("Page text\n[[END]]\nrambling on", "length")
    ]

    assert llm.chat(MESSAGES, max_tokens=100, stop_marker="[[END]]") == "Page text"
    assert models_called(model_client) == [llm.PRIMARY_MODEL]


def test_reply_without_the_stop_marker_is_returned_whole(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["Page text, no marker"]

    assert (
        llm.chat(MESSAGES, max_tokens=100, stop_marker="[[END]]")
        == "Page text, no marker"
    )


def test_reply_is_stripped(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["\n\n  <h2>Summary</h2>  \n"]

    assert llm.chat(MESSAGES, max_tokens=100) == "<h2>Summary</h2>"


# -------------------------------------------------------------------
# Structured output and starting at the fallback
# -------------------------------------------------------------------
def test_no_format_is_sent_unless_asked(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["ok"]

    llm.chat(MESSAGES, max_tokens=10)

    assert model_client.calls[0]["format"] is None


def test_a_schema_is_sent_as_the_format_to_each_model(model_client):
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    model_client.replies[llm.PRIMARY_MODEL] = [ConnectionError("down")]
    model_client.replies[llm.FALLBACK_MODEL] = ['{"a": "x"}']

    assert llm.chat(MESSAGES, max_tokens=10, format=schema) == '{"a": "x"}'
    assert [c["format"] for c in model_client.calls] == [schema, schema]


def test_starting_at_the_fallback_skips_the_primary(model_client):
    model_client.replies[llm.FALLBACK_MODEL] = ["from the fallback"]

    assert (
        llm.chat(MESSAGES, max_tokens=10, model_role="fallback") == "from the fallback"
    )
    assert models_called(model_client) == [llm.FALLBACK_MODEL]


def test_a_failing_fallback_has_no_model_after_it(model_client):
    model_client.replies[llm.FALLBACK_MODEL] = [ConnectionError("refused")]

    with pytest.raises(llm.ModelOutputError, match=f"{llm.FALLBACK_MODEL}: refused"):
        llm.chat(MESSAGES, max_tokens=10, model_role="fallback")
    assert models_called(model_client) == [llm.FALLBACK_MODEL]


def test_a_call_that_refuses_the_fallback_runs_only_the_primary(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["from the primary"]

    assert llm.chat(MESSAGES, max_tokens=10, fallback=False) == "from the primary"
    assert models_called(model_client) == [llm.PRIMARY_MODEL]


@pytest.mark.parametrize(
    "failure, error",
    [
        (ConnectionError("refused"), llm.ModelsDownError),
        (("cut", "length"), llm.OutputCappedError),
    ],
)
def test_a_failing_primary_with_no_fallback_fails_the_call(
    model_client, failure, error
):
    model_client.replies[llm.PRIMARY_MODEL] = [failure]
    model_client.replies[llm.FALLBACK_MODEL] = ["never asked"]

    with pytest.raises(error):
        llm.chat(MESSAGES, max_tokens=10, fallback=False)
    assert models_called(model_client) == [llm.PRIMARY_MODEL]


def test_a_primary_switched_off_with_no_fallback_has_no_model(model_client):
    for _ in range(model_health.FAILURES):
        model_health.failed(llm.PRIMARY_MODEL, "primary", ConnectionError("down"))
    model_client.replies[llm.FALLBACK_MODEL] = ["never asked"]

    with pytest.raises(llm.ModelUnavailableError):
        llm.chat(MESSAGES, max_tokens=10, fallback=False)
    assert model_client.calls == []


def test_a_call_cant_start_at_the_fallback_and_refuse_it(model_client):
    with pytest.raises(ValueError):
        llm.chat(MESSAGES, max_tokens=10, model_role="fallback", fallback=False)


def test_an_unknown_role_is_refused(model_client):
    with pytest.raises(ValueError, match="unknown model role"):
        llm.chat(MESSAGES, max_tokens=10, model_role="tertiary")


def test_model_for_names_the_configured_models():
    assert llm.model_for("primary") == llm.PRIMARY_MODEL
    assert llm.model_for("fallback") == llm.FALLBACK_MODEL


def test_a_stream_that_ends_without_its_final_chunk_is_not_a_reply(
    model_client, monkeypatch
):
    # "| Hb | 13." and then nothing: never taken as the whole reply.
    real_chat = model_client.chat

    def cut_stream(**kw):
        if kw["model"] != llm.PRIMARY_MODEL:
            return real_chat(**kw)
        model_client.calls.append({"model": kw["model"]})
        return iter(
            [SimpleNamespace(message=SimpleNamespace(content="| Hb | 13.",
                                                     tool_calls=None),
                             done=False, done_reason=None)]
        )  # fmt: skip

    monkeypatch.setattr(model_client, "chat", cut_stream)
    model_client.replies[llm.FALLBACK_MODEL] = ["| Hb | 13.2 |"]

    assert llm.chat(MESSAGES, max_tokens=100) == "| Hb | 13.2 |"
    assert models_called(model_client) == [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]


@pytest.mark.parametrize(
    "error, outage",
    [
        (ollama.ResponseError("bad request", 400), False),
        (ollama.ResponseError("model not found", 404), False),
        (ollama.ResponseError("server error", 500), True),
        (ollama.ResponseError("error mid-stream"), True),  # no HTTP status: -1
        (ConnectionError("refused"), True),
        (llm.IncompleteReplyError("cut"), True),
        (httpx.ReadTimeout("timed out"), True),
    ],
)
def test_only_server_trouble_is_an_outage(error, outage):
    assert llm.is_outage(error) is outage


# -------------------------------------------------------------------
# The transport: local only, and a stream that can't be decoded
# -------------------------------------------------------------------
def test_the_client_uses_no_proxy_and_follows_no_redirect(monkeypatch):
    # A proxy or a redirect would send a page image off this machine though
    # OLLAMA_HOST is local; the same goes for every provider's client.
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("ALL_PROXY", "http://proxy.invalid:8080")
    spec = importlib.util.spec_from_file_location("llm_fresh", llm.__file__)
    fresh = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "llm_fresh", fresh)
    monkeypatch.setenv("INTELLIDOCS_PRIMARY_PROVIDER", "nvidia")
    spec.loader.exec_module(fresh)
    router = fresh._client
    clients = [router.default, *router.routes.values()]
    assert any(isinstance(c, fresh.providers.OpenAICompatClient) for c in clients)
    for client in clients:
        http = getattr(client, "_http", None) or client._client
        assert http.follow_redirects is False
        assert not http.trust_env
        assert not any(http._mounts.values())


def _over_http(monkeypatch, bodies):
    """llm's client over an offline transport answering `bodies` in order."""
    answers = iter(bodies)

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        return httpx.Response(200, content=next(answers))

    client = ollama.Client(
        host="http://127.0.0.1:11434", transport=httpx.MockTransport(handler)
    )
    monkeypatch.setattr(llm, "_client", client)


GOOD = b'{"message": {"role": "assistant", "content": "fine"}, "done": true}'


@pytest.mark.parametrize("bad", [b'{"message": {"cont', b'{"message": 5}'])
def test_a_malformed_stream_falls_back(monkeypatch, bad):
    _over_http(monkeypatch, [bad, GOOD])
    assert llm.chat(MESSAGES, max_tokens=10) == "fine"


def test_a_malformed_chunk_s_text_is_not_in_the_error(monkeypatch):
    _over_http(monkeypatch, [b'{"message": "Haemoglobin 7.2'] * 2)
    with pytest.raises(llm.ModelsDownError) as e:
        llm.chat(MESSAGES, max_tokens=10)
    assert "Haemoglobin" not in str(e.value)
