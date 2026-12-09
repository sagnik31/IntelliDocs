"""
Where each configured model runs: its provider.

A provider is either Ollama (the default, on OLLAMA_HOST or a base URL of
its own) or a server that speaks the OpenAI chat-completions API: one on
this machine (llama.cpp, vLLM, LM Studio) or a hosted free tier (NVIDIA
NIM, Mistral, Gemini). Each role picks one with INTELLIDOCS_PRIMARY_PROVIDER and
INTELLIDOCS_FALLBACK_PROVIDER; the provider belongs to the model the role names,
so an eval that swaps the two models keeps each on its own provider.

The OpenAI adapter answers like ollama.Client (`chat()` yields Ollama-shaped
chunks, `list()` lists models), so llm.py, the cassettes and the test fakes
see one interface whatever serves the model. A rate-limited reply (HTTP
429) is retried after the provider's Retry-After, then raised as an outage,
so a used-up daily quota stops an eval run for `--resume` instead of
scoring documents as failed.

Which models may receive which documents is llm.py's cloud guard; this
module only says where a model runs. See
docs/adr/0005-local-models-with-fallback.md.
"""

import base64
import json
import os
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

import httpx
import ollama

ROLES = ("primary", "fallback")
SYNTHETIC_DEPLOYMENT_ENV = "INTELLIDOCS_SYNTHETIC_DEPLOYMENT"


class ProviderConfigError(RuntimeError):
    """A provider setting is unknown, missing or contradicts another."""


@dataclass(frozen=True)
class Preset:
    """
    A kind of provider. `cloud` presets always run off this machine; the
    others are local exactly when their base URL is this machine. `renames`
    maps an OpenAI request field to the provider's name for it, `drops`
    lists fields it rejects, and `no_think` is what the request carries to
    turn a model's thinking off (llm.py always asks for it off).
    """

    name: str
    kind: Literal["ollama", "openai"]
    base_url: str | None = None
    api_key_env: str | None = None
    requests_per_minute: int | None = None
    cloud: bool = False
    renames: Mapping[str, str] = field(default_factory=dict)
    drops: frozenset[str] = frozenset()
    no_think: Mapping[str, object] = field(default_factory=dict)


PRESETS: dict[str, Preset] = {
    p.name: p
    for p in (
        Preset("ollama", "ollama"),
        # Any OpenAI-compatible server; the base URL is required, the key
        # optional (servers on this machine usually take none).
        Preset("openai", "openai", api_key_env="INTELLIDOCS_OPENAI_API_KEY"),
        # Free tiers that take no card. Their limits change: the rates
        # here only space requests out, and a 429 is still retried.
        Preset(
            "nvidia", "openai", "https://integrate.api.nvidia.com/v1",
            "NVIDIA_API_KEY", 40, cloud=True,
            no_think={"chat_template_kwargs": {"enable_thinking": False}},
        ),
        Preset(
            "mistral", "openai", "https://api.mistral.ai/v1",
            "MISTRAL_API_KEY", 60, cloud=True, renames={"seed": "random_seed"},
        ),
        Preset(
            "gemini", "openai",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "GEMINI_API_KEY", 15, cloud=True,
        ),
    )
}  # fmt: skip


@dataclass(frozen=True)
class ModelProvider:
    """Where one model runs, with its settings resolved."""

    model: str
    preset: Preset
    base_url: str
    requests_per_minute: int | None
    extra_body: Mapping[str, object]

    @property
    def name(self) -> str:
        return self.preset.name

    @property
    def host(self) -> str:
        return httpx.URL(self.base_url).host


def synthetic_deployment(environ: Mapping[str, str] = os.environ) -> bool:
    """
    Whether this deployment declares that its database holds synthetic
    documents only, which lets the running service send them to cloud
    models: INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1, and only with INTELLIDOCS_ENV=dev, the
    environment the synthetic dataset is loaded into. Evals mark their own
    documents synthetic and don't need it.
    """
    return (
        environ.get(SYNTHETIC_DEPLOYMENT_ENV, "") == "1"
        and environ.get("INTELLIDOCS_ENV", "") == "dev"
    )


def offline_replies(environ: Mapping[str, str] = os.environ) -> bool:
    """
    Whether model calls are answered offline, from recorded replies and the
    synthetic datasets' answer keys (evals/offline.py), for a development
    walk of the app: INTELLIDOCS_OFFLINE_REPLIES=1, refused (OfflineRefused)
    unless INTELLIDOCS_ENV=dev and outside desktop mode.
    """
    if environ.get(OFFLINE_REPLIES_ENV, "").strip() != "1":
        return False
    if environ.get("INTELLIDOCS_ENV", "").strip() != "dev":
        raise OfflineRefused(
            f"{OFFLINE_REPLIES_ENV}=1 is allowed only with INTELLIDOCS_ENV=dev"
        )
    if environ.get("INTELLIDOCS_MODE", "").strip().lower() == "desktop":
        raise OfflineRefused(
            f"{OFFLINE_REPLIES_ENV}=1 is never allowed in desktop mode"
        )
    return True


OFFLINE_REPLIES_ENV = "INTELLIDOCS_OFFLINE_REPLIES"


class OfflineRefused(RuntimeError):
    """Offline replies were asked for where they are not allowed."""


def _ollama_url(host: str | None) -> str:
    from ollama._client import _parse_host

    return _parse_host(host)


def _resolve(
    role: str, model: str, environ: Mapping[str, str]
) -> ModelProvider:  # fmt: skip
    prefix = f"INTELLIDOCS_{role.upper()}_"
    name = environ.get(prefix + "PROVIDER", "ollama").strip().lower() or "ollama"
    preset = PRESETS.get(name)
    if preset is None:
        raise ProviderConfigError(
            f"{prefix}PROVIDER: unknown provider {name!r}; "
            f"choose one of {', '.join(sorted(PRESETS))}"
        )
    override = environ.get(prefix + "BASE_URL", "").strip() or None
    if preset.kind == "ollama":
        base_url = _ollama_url(override or environ.get("OLLAMA_HOST"))
    else:
        base_url = (override or preset.base_url or "").rstrip("/")
        if not base_url:
            raise ProviderConfigError(f"{prefix}BASE_URL is required for {name!r}")
    rpm = preset.requests_per_minute
    if environ.get(prefix + "RPM", "").strip():
        try:
            rpm = int(environ[prefix + "RPM"]) or None  # 0: no spacing
        except ValueError:
            raise ProviderConfigError(f"{prefix}RPM must be a whole number") from None
    extra = {}
    if environ.get(prefix + "EXTRA_BODY", "").strip():
        try:
            extra = json.loads(environ[prefix + "EXTRA_BODY"])
        except json.JSONDecodeError:
            extra = None
        if not isinstance(extra, dict):
            raise ProviderConfigError(f"{prefix}EXTRA_BODY must be a JSON object")
    return ModelProvider(model, preset, base_url, rpm, extra)


def configured(
    models: Mapping[str, str], environ: Mapping[str, str] = os.environ
) -> dict[str, ModelProvider]:
    """
    The provider of each configured model, keyed by its name in lower case.
    `models` maps each role to its model, as config.py names them.
    """
    found: dict[str, ModelProvider] = {}
    for role in ROLES:
        provider = _resolve(role, models[role], environ)
        key = models[role].strip().lower()
        if key in found and _where(found[key]) != _where(provider):
            raise ProviderConfigError(
                "the primary and the fallback name the same model "
                "on different providers"
            )
        found[key] = provider
    return found


def _where(p: ModelProvider) -> tuple:
    return (p.name, p.base_url, p.requests_per_minute, json.dumps(p.extra_body))


def provider_for(
    model: str, models: Mapping[str, str], environ: Mapping[str, str] = os.environ
) -> ModelProvider:
    """
    The provider of `model`: its role's when it is configured, else Ollama
    on OLLAMA_HOST, where llm.py has always sent an unconfigured name.
    """
    found = configured(models, environ).get(model.strip().lower())
    if found is not None:
        return found
    return ModelProvider(
        model, PRESETS["ollama"], _ollama_url(environ.get("OLLAMA_HOST")), None, {}
    )


# -------------------------------------------------------------------
# Clients
# -------------------------------------------------------------------
class ModelRouter:
    """
    One client for llm.py: sends each call to the client of its model's
    provider, and an unconfigured model to `default` (Ollama on OLLAMA_HOST).
    """

    def __init__(self, default, routes: Mapping[str, object]):
        self.default = default
        self.routes = {m.lower(): c for m, c in routes.items()}

    def client_for(self, model: str):
        return self.routes.get(model.strip().lower(), self.default)

    def chat(self, *, model, **kwargs):
        return self.client_for(model).chat(model=model, **kwargs)

    def embed(self, *, model, **kwargs):
        """
        An embedding request, always to Ollama on OLLAMA_HOST (`default`):
        the router model is never served by another provider.
        """
        return self.default.embed(model=model, **kwargs)

    def list(self):
        """Every client's models; raises only when none could be listed."""
        models, error = [], None
        clients = [self.default, *self.routes.values()]
        for client in {id(c): c for c in clients}.values():
            try:
                models.extend(client.list().models)
            except Exception as e:  # one provider down hides only its models
                error = error or e
        if not models and error is not None:
            raise error
        return SimpleNamespace(models=models)


def build_client(
    models: Mapping[str, str],
    *,
    timeout: float,
    environ: Mapping[str, str] = os.environ,
) -> ModelRouter:
    """The client llm.py calls, for the configured models."""

    def ollama_client(host: str | None):
        # No proxy from the environment and no redirect: the cloud guard
        # decides by where a request is addressed, so nothing may move it.
        return ollama.Client(
            host=host, timeout=timeout, trust_env=False, follow_redirects=False
        )

    default = ollama_client(None)
    routes, clients = {}, {}
    for model, provider in configured(models, environ).items():
        key = (provider.name, provider.base_url)
        if key not in clients:
            if provider.preset.kind == "ollama":
                clients[key] = ollama_client(provider.base_url)
            else:
                clients[key] = OpenAICompatClient(
                    provider, timeout=timeout, environ=environ
                )
        routes[model] = clients[key]
    return ModelRouter(default, routes)


class OpenAICompatClient:
    """
    An OpenAI chat-completions server behind the interface of ollama.Client.

    Replies are requested whole (`stream: false`): providers stream tool
    calls in ways that differ, and a whole reply carries the token counts.
    The call's first-token time is then its whole time. Errors are raised as
    ollama.ResponseError with the HTTP status, so llm.py's fallback and
    circuit breaker treat them as they treat Ollama's. Error text is the
    status and the provider's error code only, never its message, which may
    quote the request.
    """

    MAX_RATE_LIMIT_RETRIES = 4
    LONGEST_RETRY_WAIT = 90.0

    def __init__(
        self,
        provider: ModelProvider,
        *,
        timeout: float,
        environ: Mapping[str, str] = os.environ,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.provider = provider
        self._environ = environ
        self._sleep, self._clock = sleep, clock
        self._http = httpx.Client(
            timeout=timeout,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )
        self._lock = threading.Lock()
        self._next_at = 0.0

    def list(self):
        """No provider gives weight digests: the model is listed without one."""
        return SimpleNamespace(
            models=[SimpleNamespace(model=self.provider.model, digest=None)]
        )

    def chat(self, *, model, messages, stream, think, options, format=None, tools=None):
        # A generator, so the request goes out when llm.py starts reading,
        # inside its error handling, as Ollama's streamed call does.
        body = self._body(model, messages, think, options, format, tools)
        started = time.monotonic()
        data = self._post(body)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise ollama.ResponseError(
                f"{self.provider.name} sent a reply with no message", -1
            ) from None
        if not _well_formed(choice, message, data.get("usage")):
            # A reply of the wrong shape is the provider's failure, which
            # llm.py handles like any other (the fallback is tried), never
            # an exception of the adapter's own. See
            # docs/adr/0005-local-models-with-fallback.md.
            raise ollama.ResponseError(
                f"{self.provider.name} sent a reply of the wrong shape", -1
            )
        usage = data.get("usage") or {}
        yield SimpleNamespace(
            message=SimpleNamespace(
                content=_text(message.get("content")),
                tool_calls=_tool_calls(message.get("tool_calls")) or None,
            ),
            done=True,
            done_reason="length" if choice.get("finish_reason") == "length" else "stop",
            prompt_eval_count=_int(usage.get("prompt_tokens")),
            eval_count=_int(usage.get("completion_tokens")),
            total_duration=round((time.monotonic() - started) * 1e9),
        )

    def _body(self, model, messages, think, options, format, tools) -> dict:
        options = options or {}
        body: dict = {
            "model": model,
            "messages": openai_messages(messages),
            "stream": False,
            "temperature": options.get("temperature"),
            "presence_penalty": options.get("presence_penalty"),
            "seed": options.get("seed"),
            "max_tokens": options.get("num_predict"),
            "stop": options.get("stop"),
        }
        if format is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "reply", "schema": format},
            }
        if tools:
            body["tools"] = tools
        if think is False:
            body.update(self.provider.preset.no_think)
        body.update(self.provider.extra_body)
        preset = self.provider.preset
        return {
            preset.renames.get(k, k): v
            for k, v in body.items()
            if v is not None and k not in preset.drops
        }

    def _api_key(self) -> str | None:
        env = self.provider.preset.api_key_env
        key = self._environ.get(env, "").strip() if env else ""
        if not key and self.provider.preset.cloud:
            raise ollama.ResponseError(f"{env} is not set", 401)
        return key or None

    def _wait_turn(self) -> None:
        """Space requests out to the provider's requests per minute."""
        rpm = self.provider.requests_per_minute
        if not rpm:
            return
        with self._lock:
            now = self._clock()
            wait = self._next_at - now
            self._next_at = max(now, self._next_at) + 60.0 / rpm
        if wait > 0:
            self._sleep(wait)

    def _post(self, body: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        key = self._api_key()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        url = self.provider.base_url + "/chat/completions"
        for attempt in range(self.MAX_RATE_LIMIT_RETRIES + 1):
            self._wait_turn()
            response = self._http.post(url, json=body, headers=headers)
            if response.status_code != 429:
                break
            if attempt < self.MAX_RATE_LIMIT_RETRIES:
                self._sleep(self._retry_wait(response, attempt))
        if response.status_code >= 400:
            raise ollama.ResponseError(self._error(response), response.status_code)
        try:
            return response.json()
        except ValueError:
            raise ollama.ResponseError(
                f"{self.provider.name} sent a reply that is not JSON", -1
            ) from None

    def _retry_wait(self, response: httpx.Response, attempt: int) -> float:
        try:
            wait = float(response.headers.get("retry-after", ""))
        except ValueError:
            wait = 5.0 * 2**attempt
        return min(max(wait, 1.0), self.LONGEST_RETRY_WAIT)

    def _error(self, response: httpx.Response) -> str:
        text = f"{self.provider.name} answered HTTP {response.status_code}"
        if response.status_code == 429:
            text += " (rate limit or quota used up)"
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, list) and data:  # Gemini sends a list of errors
            data = data[0]
        error = data.get("error") if isinstance(data, dict) else None
        if not isinstance(error, dict):
            return text
        # A word-like code says what went wrong without quoting the request.
        for name in ("code", "type", "status"):
            code = error.get(name)
            if isinstance(code, str) and code.replace("_", "").isalnum():
                return f"{text}, {code[:40]}"
        return text


# -------------------------------------------------------------------
# Ollama messages to OpenAI messages, OpenAI replies to Ollama chunks
# -------------------------------------------------------------------
def openai_messages(messages: list[dict]) -> list[dict]:
    """
    Ollama-shaped messages as the OpenAI API takes them: images as data
    URLs after the text, an assistant's tool calls with ids, and each tool
    result tied to the call it answers, in order. Ids are nine letters and
    digits, the form Mistral requires.
    """
    out: list[dict] = []
    waiting: list[str] = []
    count = 0
    for m in messages:
        role = m.get("role")
        if role == "tool":
            call_id = waiting.pop(0) if waiting else f"call{count:05d}"
            tool = {"role": "tool", "tool_call_id": call_id,
                    "content": m.get("content") or ""}  # fmt: skip
            if m.get("tool_name"):
                tool["name"] = m["tool_name"]
            out.append(tool)
            continue
        text = m.get("content") or ""
        images = m.get("images") or ()
        message: dict = {"role": role}
        if images:
            message["content"] = [{"type": "text", "text": text}] + [
                {"type": "image_url", "image_url": {"url": data_url(i)}} for i in images
            ]
        else:
            message["content"] = text
        calls = m.get("tool_calls") or ()
        if calls:
            message["tool_calls"], waiting = [], []
            for c in calls:
                fn = c["function"] if isinstance(c, dict) else c.function
                name = fn["name"] if isinstance(fn, dict) else fn.name
                args = fn["arguments"] if isinstance(fn, dict) else fn.arguments
                call_id = f"call{count:05d}"
                count += 1
                waiting.append(call_id)
                message["tool_calls"].append({
                    "id": call_id,
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": args if isinstance(args, str)
                        else json.dumps(dict(args or {})),
                    },
                })  # fmt: skip
        out.append(message)
    return out


def image_bytes(image) -> bytes:
    """An image as Ollama accepts it (bytes, a path, base64, ollama.Image)."""
    if isinstance(image, ollama.Image):
        image = image.value
    if isinstance(image, Path):
        return image.read_bytes()
    if isinstance(image, str):
        if len(image) < 1024 and Path(image).is_file():
            return Path(image).read_bytes()
        return base64.b64decode(image)
    return bytes(image)


def data_url(image) -> str:
    data = image_bytes(image)
    mime = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


def _well_formed(choice, message, usage) -> bool:
    """Whether a completion has the shape the adapter reads: a message
    object whose content is text, parts or nothing, tool calls (if any) a
    list of objects with a function object, and usage (if any) an object."""
    if not isinstance(choice, dict) or not isinstance(message, dict):
        return False
    if not isinstance(message.get("content"), (str, list, type(None))):
        return False
    calls = message.get("tool_calls")
    if calls is not None and not (
        isinstance(calls, list)
        and all(
            isinstance(c, dict) and isinstance(c.get("function"), dict) for c in calls
        )
    ):
        return False
    return usage is None or isinstance(usage, dict)


def _text(content) -> str:
    if isinstance(content, list):  # content parts
        return "".join(
            p.get("text", "") for p in content if isinstance(p, dict)
        )  # fmt: skip
    return content or ""


def _tool_calls(calls) -> list:
    found = []
    for c in calls or ():
        fn = (c or {}).get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass  # as the model wrote it: the caller validates arguments
        found.append(
            SimpleNamespace(
                function=SimpleNamespace(name=fn.get("name") or "", arguments=args)
            )
        )
    return found


def _int(value) -> int | None:
    return value if isinstance(value, int) else None


def describe(models: Mapping[str, str], environ=os.environ) -> dict[str, dict]:
    """
    Each configured model's provider and every setting that changes its
    requests (the base URL, without any user, password or query; the rate;
    the extra body), for run fingerprints. Never an API key: only the name
    of the variable holding it is configured, and it is left out.
    """
    return {
        m: {
            "provider": p.name,
            "base_url": str(
                httpx.URL(p.base_url).copy_with(
                    username=None, password=None, query=None
                )  # fmt: skip
            ),
            "requests_per_minute": p.requests_per_minute,
            "extra_body": dict(p.extra_body),
        }
        for m, p in sorted(configured(models, environ).items())
    }
