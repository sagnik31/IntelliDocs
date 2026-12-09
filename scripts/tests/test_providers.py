"""
Model providers (providers.py): settings, routing, and the OpenAI-compatible
adapter against a fake HTTP server (httpx.MockTransport), so no test leaves
this machine.
"""

import json

import httpx
import ollama
import pytest

import llm
import providers

MODELS = {"primary": "qwen3.5:4b", "fallback": "gemma4:e2b"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16


# -------------------------------------------------------------------
# Settings
# -------------------------------------------------------------------
def test_ollama_on_ollama_host_is_the_default():
    found = providers.configured(MODELS, {})
    assert {p.name for p in found.values()} == {"ollama"}
    assert found["qwen3.5:4b"].host == "127.0.0.1"


def test_a_role_names_its_provider_base_url_rate_and_extra_body():
    environ = {
        "INTELLIDOCS_PRIMARY_PROVIDER": "NVIDIA",
        "INTELLIDOCS_PRIMARY_RPM": "10",
        "INTELLIDOCS_PRIMARY_EXTRA_BODY": '{"top_p": 1}',
        "INTELLIDOCS_FALLBACK_PROVIDER": "openai",
        "INTELLIDOCS_FALLBACK_BASE_URL": "http://127.0.0.1:8000/v1/",
    }
    found = providers.configured(MODELS, environ)
    primary, fallback = found["qwen3.5:4b"], found["gemma4:e2b"]
    assert primary.name == "nvidia" and primary.preset.cloud
    assert primary.base_url == "https://integrate.api.nvidia.com/v1"
    assert primary.requests_per_minute == 10
    assert primary.extra_body == {"top_p": 1}
    assert fallback.base_url == "http://127.0.0.1:8000/v1"
    assert fallback.requests_per_minute is None
    assert providers.describe(MODELS, environ) == {
        "gemma4:e2b": {
            "provider": "openai",
            "base_url": "http://127.0.0.1:8000/v1",
            "requests_per_minute": None,
            "extra_body": {},
        },
        "qwen3.5:4b": {
            "provider": "nvidia",
            "base_url": "https://integrate.api.nvidia.com/v1",
            "requests_per_minute": 10,
            "extra_body": {"top_p": 1},
        },
    }


def test_a_description_holds_no_key_or_credentials():
    environ = {
        "INTELLIDOCS_PRIMARY_PROVIDER": "openai",
        "INTELLIDOCS_PRIMARY_BASE_URL": "https://user:secret@host.example/v1?key=k1",
        "OPENAI_API_KEY": "sk-not-in-the-fingerprint",
    }
    text = str(providers.describe(MODELS, environ))
    assert "secret" not in text and "k1" not in text and "sk-not" not in text
    assert "host.example/v1" in text


def test_a_rate_of_zero_turns_spacing_off():
    environ = {
        "INTELLIDOCS_PRIMARY_PROVIDER": "mistral",
        "INTELLIDOCS_PRIMARY_RPM": "0",
    }
    assert (
        providers.configured(MODELS, environ)["qwen3.5:4b"].requests_per_minute is None
    )


@pytest.mark.parametrize(
    "environ, message",
    [({"INTELLIDOCS_PRIMARY_PROVIDER": "acme"}, "unknown provider"),
     ({"INTELLIDOCS_PRIMARY_PROVIDER": "openai"}, "BASE_URL is required"),
     ({"INTELLIDOCS_PRIMARY_RPM": "fast"}, "whole number"),
     ({"INTELLIDOCS_PRIMARY_EXTRA_BODY": "[1]"}, "JSON object"),
     ({"INTELLIDOCS_PRIMARY_EXTRA_BODY": "{"}, "JSON object")],
)  # fmt: skip
def test_settings_that_cannot_be_read_are_refused(environ, message):
    with pytest.raises(providers.ProviderConfigError, match=message):
        providers.configured(MODELS, environ)


def test_one_model_on_two_providers_is_refused():
    same = {"primary": "m", "fallback": "M"}
    with pytest.raises(providers.ProviderConfigError, match="same model"):
        providers.configured(same, {"INTELLIDOCS_FALLBACK_PROVIDER": "gemini"})
    assert len(providers.configured(same, {})) == 1  # same provider: fine


def test_an_unconfigured_model_goes_to_ollama():
    found = providers.provider_for("llama3:8b", MODELS, {"OLLAMA_HOST": "10.0.0.5"})
    assert found.name == "ollama" and found.host == "10.0.0.5"


def test_the_synthetic_deployment_flag_is_exactly_one_and_dev_only():
    dev = {"INTELLIDOCS_ENV": "dev"}
    assert providers.synthetic_deployment(
        {**dev, "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1"}
    )
    for value in ("", "0", "true", "yes"):
        environ = {**dev, "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": value}
        assert not providers.synthetic_deployment(environ)
    for env in ("", "prod", "DEV"):
        environ = {"INTELLIDOCS_ENV": env, "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1"}
        assert not providers.synthetic_deployment(environ)


def test_calls_are_recorded_under_their_provider(monkeypatch):
    monkeypatch.setenv("INTELLIDOCS_PRIMARY_PROVIDER", "mistral")
    assert llm.provider_name(llm.PRIMARY_MODEL) == "mistral"
    assert llm.provider_name(llm.FALLBACK_MODEL) == "ollama"
    monkeypatch.setenv("INTELLIDOCS_PRIMARY_PROVIDER", "acme")
    assert llm.provider_name(llm.PRIMARY_MODEL) == "unknown"


def test_a_rate_limit_is_an_outage_and_other_4xx_are_not():
    assert llm.is_outage(ollama.ResponseError("slow down", 429))
    assert not llm.is_outage(ollama.ResponseError("bad request", 400))
    assert not llm.is_outage(ollama.ResponseError("no key", 401))
    assert llm.is_outage(ollama.ResponseError("down", 503))


# -------------------------------------------------------------------
# Routing
# -------------------------------------------------------------------
class Named:
    def __init__(self, name, models=(), error=None):
        self.name, self.models, self.error = name, models, error

    def chat(self, *, model, **kwargs):
        return (self.name, model)

    def list(self):
        if self.error:
            raise self.error
        return type("L", (), {"models": list(self.models)})()


def test_the_router_sends_each_model_to_its_client():
    router = providers.ModelRouter(Named("default"), {"Qwen": Named("nim")})
    assert router.chat(model="qwen", messages=[]) == ("nim", "qwen")
    assert router.chat(model="other", messages=[]) == ("default", "other")


def test_the_router_lists_what_it_can():
    down = Named("default", error=ConnectionError("no ollama"))
    router = providers.ModelRouter(down, {"q": Named("nim", models=["q"])})
    assert router.list().models == ["q"]
    with pytest.raises(ConnectionError):
        providers.ModelRouter(down, {}).list()


def test_build_client_shares_one_client_per_provider_and_url():
    environ = {
        "INTELLIDOCS_PRIMARY_PROVIDER": "nvidia",
        "INTELLIDOCS_FALLBACK_PROVIDER": "nvidia",
    }
    router = providers.build_client(MODELS, timeout=5, environ=environ)
    primary, fallback = router.client_for("qwen3.5:4b"), router.client_for("gemma4:e2b")
    assert isinstance(primary, providers.OpenAICompatClient) and primary is fallback
    assert isinstance(router.client_for("unlisted"), ollama.Client)


# -------------------------------------------------------------------
# The OpenAI-compatible adapter
# -------------------------------------------------------------------
class Server:
    """A fake chat-completions server: replies in order, requests kept."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json=reply)

    def body(self, i=-1) -> dict:
        return json.loads(self.requests[i].content)


def completion(content="ok", finish="stop", tool_calls=None, usage=True):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    data = {"choices": [{"message": message, "finish_reason": finish}]}
    if usage:
        data["usage"] = {"prompt_tokens": 12, "completion_tokens": 3}
    return data


def adapter(server, name="nvidia", environ=None, sleeps=None, **settings):
    environ = {"NVIDIA_API_KEY": "k", "MISTRAL_API_KEY": "k", **(environ or {})}
    provider = providers.configured(
        MODELS, {"INTELLIDOCS_PRIMARY_PROVIDER": name, **settings, **environ}
    )["qwen3.5:4b"]
    sleeps = [] if sleeps is None else sleeps
    return providers.OpenAICompatClient(
        provider,
        timeout=5,
        environ=environ,
        transport=httpx.MockTransport(server),
        sleep=sleeps.append,
        clock=lambda: 0.0,
    )


def chat(client, messages=None, **kwargs):
    options = {**llm.GENERATION_OPTIONS, "num_ctx": 16384, "num_predict": 100}
    options.update(kwargs.pop("options", {}))
    return list(
        client.chat(
            model="qwen3.5:4b",
            messages=messages or [{"role": "user", "content": "Parse this."}],
            stream=True,
            think=False,
            options=options,
            **kwargs,
        )
    )


def test_a_reply_comes_back_as_one_final_ollama_chunk():
    server = Server(completion("the answer"))
    [chunk] = chat(adapter(server))
    assert chunk.done and chunk.done_reason == "stop"
    assert chunk.message.content == "the answer" and chunk.message.tool_calls is None
    assert (chunk.prompt_eval_count, chunk.eval_count) == (12, 3)
    assert isinstance(chunk.total_duration, int)
    request = server.requests[0]
    assert str(request.url) == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer k"


def test_the_request_carries_the_generation_options():
    server = Server(completion())
    schema = {"type": "object"}
    chat(adapter(server), options={"stop": ["<END>"]}, format=schema)
    body = server.body()
    assert body["stream"] is False
    assert (body["temperature"], body["seed"], body["presence_penalty"]) == (0, 0, 0)
    assert body["max_tokens"] == 100 and body["stop"] == ["<END>"]
    assert body["response_format"]["json_schema"]["schema"] == schema
    assert "num_ctx" not in body and "num_predict" not in body
    assert body["chat_template_kwargs"] == {"enable_thinking": False}  # think off


def test_a_preset_renames_what_its_provider_calls_otherwise():
    server = Server(completion())
    chat(adapter(server, "mistral"))
    body = server.body()
    assert body["random_seed"] == 0 and "seed" not in body
    assert "chat_template_kwargs" not in body


def test_extra_body_is_sent_as_given():
    server = Server(completion())
    chat(adapter(server, INTELLIDOCS_PRIMARY_EXTRA_BODY='{"top_k": 1}'))
    assert server.body()["top_k"] == 1


def test_a_capped_reply_says_length():
    [chunk] = chat(adapter(Server(completion("cut", finish="length"))))
    assert chunk.done_reason == "length"


def test_a_reply_without_usage_has_no_counts():
    [chunk] = chat(adapter(Server(completion(usage=False))))
    assert chunk.prompt_eval_count is None and chunk.eval_count is None


def test_page_images_go_as_data_urls_after_the_text(tmp_path):
    path = tmp_path / "page.png"
    path.write_bytes(PNG)
    server = Server(completion())
    messages = [{"role": "user", "content": "Read.", "images": [PNG, JPEG, path]}]
    chat(adapter(server), messages)
    parts = server.body()["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "Read."}
    urls = [p["image_url"]["url"] for p in parts[1:]]
    assert urls[0].startswith("data:image/png;base64,")
    assert urls[1].startswith("data:image/jpeg;base64,")
    assert urls[2] == urls[0]


def test_tool_calls_come_back_with_parsed_arguments():
    calls = [
        {"id": "x", "type": "function",
         "function": {"name": "get_value", "arguments": '{"test": "Hb"}'}},
        {"id": "y", "type": "function",
         "function": {"name": "get_value", "arguments": "not json"}},
    ]  # fmt: skip
    [chunk] = chat(adapter(Server(completion("", tool_calls=calls))), tools=[])
    got = [(c.function.name, c.function.arguments) for c in chunk.message.tool_calls]
    assert got == [("get_value", {"test": "Hb"}), ("get_value", "not json")]


def test_a_tool_exchange_is_sent_with_matching_ids():
    tools = [{"type": "function", "function": {"name": "get_value"}}]
    messages = [
        {"role": "user", "content": "Fix it."},
        {"role": "assistant", "content": "",
         "tool_calls": [{"function": {"name": "get_value", "arguments": {"a": 1}}},
                        {"function": {"name": "get_value", "arguments": {"a": 2}}}]},
        {"role": "tool", "tool_name": "get_value", "content": "1"},
        {"role": "tool", "tool_name": "get_value", "content": "2"},
    ]  # fmt: skip
    server = Server(completion())
    chat(adapter(server), messages, tools=tools)
    body = server.body()
    assert body["tools"] == tools
    sent = body["messages"]
    ids = [c["id"] for c in sent[1]["tool_calls"]]
    assert ids == ["call00000", "call00001"]
    assert all(len(i) == 9 and i.isalnum() for i in ids)  # Mistral's form
    assert sent[1]["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
    assert [m["tool_call_id"] for m in sent[2:]] == ids
    assert sent[2]["name"] == "get_value"


def test_a_rate_limit_is_waited_out_and_retried():
    sleeps = []
    server = Server(
        httpx.Response(429, headers={"retry-after": "7"}),
        httpx.Response(429),
        completion("finally"),
    )
    [chunk] = chat(adapter(server, sleeps=sleeps, INTELLIDOCS_PRIMARY_RPM="0"))
    assert chunk.message.content == "finally"
    assert sleeps == [7.0, 10.0]  # Retry-After, then the second backoff step


def test_a_rate_limit_that_lasts_is_raised_as_429():
    limited = [httpx.Response(429, json={"error": {"code": "rate_limit"}})] * 5
    sleeps = []
    with pytest.raises(ollama.ResponseError) as err:
        chat(adapter(Server(*limited), sleeps=sleeps, INTELLIDOCS_PRIMARY_RPM="0"))
    assert err.value.status_code == 429
    assert "quota" in str(err.value) and "rate_limit" in str(err.value)
    assert len(sleeps) == providers.OpenAICompatClient.MAX_RATE_LIMIT_RETRIES


def test_requests_are_spaced_to_the_rate():
    sleeps = []
    client = adapter(Server(completion(), completion()), sleeps=sleeps)  # 40 / min
    chat(client)
    chat(client)
    assert sleeps == [1.5]


def test_an_error_names_its_status_and_code_but_never_the_message():
    body = {"error": {"code": "invalid_request", "message": "Meera Iyer is ..."}}
    server = Server(httpx.Response(400, json=body))
    with pytest.raises(ollama.ResponseError) as err:
        chat(adapter(server))
    assert err.value.status_code == 400
    assert "invalid_request" in str(err.value)
    assert "Meera" not in str(err.value)


def test_a_gemini_error_list_is_read():
    body = [{"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "x"}}]
    server = Server(httpx.Response(400, json=body))
    with pytest.raises(ollama.ResponseError, match="HTTP 400, INVALID_ARGUMENT"):
        chat(adapter(server, "gemini", environ={"GEMINI_API_KEY": "k"}))


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, text="<html>"), httpx.Response(200, json={"choices": []})],
)
def test_an_unreadable_reply_is_an_outage(response):
    with pytest.raises(ollama.ResponseError) as err:
        chat(adapter(Server(response)))
    assert err.value.status_code == -1 and llm.is_outage(err.value)


def test_a_hosted_provider_without_its_key_is_refused_before_sending():
    server = Server()
    client = adapter(server, environ={"NVIDIA_API_KEY": ""})
    with pytest.raises(ollama.ResponseError, match="NVIDIA_API_KEY") as err:
        chat(client)
    assert err.value.status_code == 401 and server.requests == []


def test_a_local_server_needs_no_key():
    server = Server(completion())
    client = adapter(
        server, "openai", INTELLIDOCS_PRIMARY_BASE_URL="http://127.0.0.1:8000/v1"
    )
    chat(client)
    assert "authorization" not in server.requests[0].headers


def test_the_adapter_lists_its_model_without_a_digest():
    [model] = adapter(Server()).list().models
    assert (model.model, model.digest) == ("qwen3.5:4b", None)


def test_llm_chat_falls_back_from_a_rate_limited_provider(model_client, monkeypatch):
    """Through llm.chat: a lasting 429 trips nothing at once, and falls back."""
    model_client.replies[llm.PRIMARY_MODEL] = [ollama.ResponseError("limit", 429)]
    model_client.replies[llm.FALLBACK_MODEL] = ["from the fallback"]
    assert llm.chat([{"role": "user", "content": "x"}], max_tokens=5) == (
        "from the fallback"
    )


@pytest.mark.parametrize(
    "data",
    [
        {"choices": [{"message": None}]},
        {"choices": [{"message": "text"}]},
        {"choices": []},
        {"choices": [None]},
        {"choices": [{"message": {"content": 5}}]},
        {"choices": [{"message": {"content": "", "tool_calls": {"a": 1}}}]},
        {"choices": [{"message": {"content": "", "tool_calls": [None]}}]},
        {"choices": [{"message": {"content": "", "tool_calls": [{"function": 1}]}}]},
        {"choices": [{"message": {"content": "x"}}], "usage": "lots"},
    ],
)
def test_a_reply_of_the_wrong_shape_is_a_provider_error(data):
    with pytest.raises(ollama.ResponseError):
        chat(adapter(Server(data)))


def test_llm_chat_falls_back_from_a_reply_of_the_wrong_shape(model_client, monkeypatch):
    """HTTP 200 with a null message: the fallback answers, not an exception."""
    from observability import context

    monkeypatch.setenv("INTELLIDOCS_PRIMARY_PROVIDER", "nvidia")
    client = adapter(Server(*[{"choices": [{"message": None}]}] * 5))
    monkeypatch.setattr(
        llm, "_client", providers.ModelRouter(model_client, {llm.PRIMARY_MODEL: client})
    )
    model_client.replies[llm.FALLBACK_MODEL] = ["from the fallback"]
    with context.synthetic_documents():
        assert llm.chat([{"role": "user", "content": "x"}], max_tokens=5) == (
            "from the fallback"
        )


def test_llm_chat_reads_a_reply_from_the_adapter(model_client, monkeypatch):
    """The whole path: llm.chat, the router, the adapter, a recorded call."""
    from observability import context

    monkeypatch.setenv("INTELLIDOCS_PRIMARY_PROVIDER", "nvidia")
    server = Server(completion("from the adapter"))
    client = adapter(server)
    monkeypatch.setattr(
        llm, "_client", providers.ModelRouter(model_client, {llm.PRIMARY_MODEL: client})
    )
    calls = []
    monkeypatch.setattr(llm, "record_model_call", calls.append)
    page = [{"role": "user", "content": "Read.", "images": [PNG]}]
    with context.synthetic_documents():
        assert llm.chat(page, max_tokens=50) == "from the adapter"
    [call] = calls
    assert (call.provider, call.status, call.complete) == ("nvidia", "ok", True)
    assert (call.prompt_tokens, call.completion_tokens) == (12, 3)
    assert call.model_digest is None and call.image_count == 1
    assert server.body()["max_tokens"] == 50
