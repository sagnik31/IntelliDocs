"""
Model calls with a primary and a fallback model.

Each model runs on its provider (providers.py): Ollama by default, or an
OpenAI-compatible server, on this machine or a hosted free tier. Whatever
serves it, a model is called through one client with Ollama's interface.

The same request goes to the fallback when the primary raises an error or
stops because it hit the token cap. Output that hit the cap is never returned:
if both models fail, ModelOutputError is raised so the job is marked failed
instead of saving a cut-off result.

Every round trip, including one that raised, is reported to the active
pipeline step, if any, as a ModelCall: model, digest, role, request options,
status, Ollama's token counts and timings, our own first-token and wall
times, and the sizes of what was sent and received (characters, image count
and pixel sizes). Never the prompt, the reply or the image bytes.

Each model has a circuit breaker (model_health): a model that keeps
failing with errors or timeouts is skipped for a cool-down, so the request
goes straight to the fallback; with every usable model skipped the call
raises ModelUnavailableError at once. When every model tried failed with an
outage and none replied, the call raises ModelsDownError.

A caller can start at the fallback (`model_role="fallback"`), e.g. when the
graph re-runs a parse the primary kept getting wrong; there is then no
model after it. A caller can also refuse the fallback (`fallback=False`):
only the primary runs, and its failure is the call's. A summary's
overview does, because the fallback falls back for reading and parsing
only, whose output the checks and routing judge: see
docs/adr/0013-model-choice-after-the-first-live-evals.md. `format` is
Ollama's structured output: a JSON schema the reply is constrained to.

chat_with_tools() is one turn of a tool-using exchange: the model may answer
with tool calls (Ollama's `tools`), which the caller runs and sends back.

Questions go first. Ollama on a CPU does one thing at a time, so while a
question about a case's records is being answered (question_priority()),
every other call (the document worker's, a summary's) waits before it
starts. A call already running is never interrupted: the gate is checked
only when a call begins, and a waiting job's lease heartbeat runs on its
own thread meanwhile. See docs/adr/0017-questions-on-a-patients-records.md.
"""

import base64
import binascii
import contextvars
import ipaddress
import json
import logging
import os
import struct
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import httpx
import ollama
from pydantic import ValidationError

import model_health
import providers
from config import FALLBACK_MODEL, NUM_CTX, PRIMARY_MODEL, ROUTER_MODEL
from observability import model_calls
from observability.context import (
    ModelCall,
    record_breaker_switch,
    record_model_call,
    synthetic_only,
)

logger = logging.getLogger("llm")

# Longest wait for Ollama to send anything (connect, or the next chunk of a
# streamed reply). Generous because on a CPU a page image can take minutes
# before the first token; it stops a stalled server from hanging a job.
MODEL_TIMEOUT_SECONDS = 600
_CONFIGURED = {"primary": PRIMARY_MODEL, "fallback": FALLBACK_MODEL}
# The host check (require_local_host) covers only where a request is addressed,
# so nothing may send it elsewhere: every provider's client ignores proxy
# settings and follows no redirect. See
# docs/adr/0005-local-models-with-fallback.md.
_client = providers.build_client(_CONFIGURED, timeout=MODEL_TIMEOUT_SECONDS)
if providers.offline_replies():
    # Development only: recorded replies and the synthetic datasets' answer
    # keys stand in for the models, for a walk of the app with none running
    # (evals/offline.py; refused outside INTELLIDOCS_ENV=dev and in desktop
    # mode).
    from evals.offline import OfflineClient

    _client = OfflineClient(_CONFIGURED)

# Deterministic output: these calls copy and condense clinical text, so there
# is nothing to gain from sampling. presence_penalty is reset because Qwen's
# default (1.5) penalises tokens that repeat, and reports legitimately repeat
# units and flags. A fixed seed makes what sampling remains (Ollama's own
# defaults, a tie at temperature 0) repeat between runs; it is kept with every
# model call's request and in every cassette entry. See
# docs/adr/0005-local-models-with-fallback.md.
GENERATION_OPTIONS = {"temperature": 0, "presence_penalty": 0, "seed": 0}


def provider_name(model: str) -> str:
    """The provider a model's calls are recorded under (model_calls.provider)."""
    try:
        return providers.provider_for(model, _CONFIGURED).name
    except providers.ProviderConfigError:
        return "unknown"


# Errors that send the request on to the fallback. Anything else is a bug
# in the request (or elsewhere) and is raised at once, after being recorded.
# httpx's TransportError covers timeouts and a refused or dropped connection:
# a streamed call raises those as they are, not as ConnectionError.
MODEL_ERRORS = (ollama.ResponseError, ConnectionError, httpx.TransportError)


class IncompleteReplyError(ConnectionError):
    """The stream ended without Ollama's final chunk: the reply may be cut short."""


class MalformedReplyError(ConnectionError):
    """A chunk of the stream was not one Ollama sends (bad JSON or fields)."""


def is_outage(error: BaseException) -> bool:
    """
    Whether a model error says the server is unwell, and so counts toward
    the circuit breaker. A 4xx answer (a bad request, an unknown model) is
    the request's fault: it still falls back, but never switches a model
    off. Ollama gives -1 for an error with no HTTP status, such as one sent
    mid-stream, which counts. So does 429: a provider's rate limit or used-up
    quota says it can't serve now, not that the request is wrong, and an
    eval run stops on it (ModelsDownError) to be resumed later.
    """
    if isinstance(error, ollama.ResponseError):
        status = error.status_code
        return status == 429 or not 400 <= status < 500
    return isinstance(error, MODEL_ERRORS)


ModelRole = Literal["primary", "fallback"]
_MODELS = {"primary": PRIMARY_MODEL, "fallback": FALLBACK_MODEL}

# "Cloud" is decided by where a model runs, not by its name: a model is
# local only when its provider is on this machine (Ollama's host, or an
# OpenAI-compatible server's base URL, resolves to a loopback address), the
# provider is not a hosted one, and the model is one of the two configured
# ones. Any other is treated as cloud, and so are names a cloud provider
# uses, Ollama's cloud-hosted tags and any listed in INTELLIDOCS_CLOUD_MODELS,
# even when configured. See docs/adr/0005-local-models-with-fallback.md.
CLOUD_MODEL_PREFIXES = ("gemini", "gpt-", "claude", "o1", "o3", "o4")
CLOUD_TAG_SUFFIXES = ("-cloud", ":cloud")


class ModelHostError(RuntimeError):
    """A configured model runs off this machine, which the service refuses."""


def ollama_host(environ=os.environ) -> str:
    """The host name the Ollama client connects to, as it resolves OLLAMA_HOST."""
    from ollama._client import _parse_host

    return httpx.URL(_parse_host(environ.get("OLLAMA_HOST"))).host


def is_local_host(host: str) -> bool:
    """
    Whether a host is this machine: localhost or a loopback address. The
    unspecified address (0.0.0.0, ::) counts too, since connecting to it
    reaches this machine; it is what OLLAMA_HOST holds when the server is
    told to listen on every interface.
    """
    if host.lower().rstrip(".") == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False  # any other name may resolve anywhere
    return address.is_loopback or address.is_unspecified


def require_local_host(environ=os.environ) -> None:
    """
    Raise ModelHostError unless OLLAMA_HOST and both configured models are
    on this machine (checked at the service's start), or the deployment is
    declared synthetic (INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1), when cloud models may
    serve it. A provider setting that can't be read is refused too.
    """
    if providers.synthetic_deployment(environ):
        providers.configured(_CONFIGURED, environ)  # settings must still read
        return
    if not is_local_host(ollama_host(environ)):
        raise ModelHostError(
            "OLLAMA_HOST must be this machine (localhost or a loopback address): "
            "documents are never sent to a model server elsewhere"
        )
    providers.configured(_CONFIGURED, environ)
    for role, model in _CONFIGURED.items():
        if is_cloud(model, environ):
            raise ModelHostError(
                f"the {role} model runs off this machine; set "
                f"{providers.SYNTHETIC_DEPLOYMENT_ENV}=1 only when every "
                "document the service holds is synthetic"
            )


MODE_ENV = "INTELLIDOCS_MODE"
DESKTOP = "desktop"
# The desktop build reads with exactly the two evaluated models and routes
# with the router model below, all on the user's own Ollama. See docs/adr/0014-desktop-release.md.
DESKTOP_MODELS = {"primary": "qwen3.5:4b", "fallback": "gemma4:e2b"}
# The router model the desktop build runs (backend/internal/desktop RouterModel).
DESKTOP_ROUTER_MODEL = "all-minilm"


def desktop_mode(environ=os.environ) -> bool:
    return environ.get(MODE_ENV, "").strip().lower() == DESKTOP


def require_desktop_local(environ=os.environ, models=None) -> None:
    """
    In desktop mode (INTELLIDOCS_MODE=desktop), raise ModelHostError unless both
    roles run their evaluated model, and the router its model, on Ollama on
    this machine, whatever else
    the environment says: no other provider or base URL, no synthetic
    declaration (a desktop install holds the user's own documents), and
    OLLAMA_HOST a loopback address. The launcher sets these itself, so
    anything else means the environment was changed under it. Outside
    desktop mode it does nothing. See docs/adr/0014-desktop-release.md.
    """
    if not desktop_mode(environ):
        return
    models = _CONFIGURED if models is None else models
    problems = []
    if environ.get(providers.SYNTHETIC_DEPLOYMENT_ENV, "").strip():
        problems.append(f"{providers.SYNTHETIC_DEPLOYMENT_ENV} is set")
    for role in providers.ROLES:
        prefix = f"INTELLIDOCS_{role.upper()}_"
        if environ.get(prefix + "PROVIDER", "ollama").strip().lower() not in (
            "", "ollama",
        ):  # fmt: skip
            problems.append(f"{prefix}PROVIDER is not ollama")
        if environ.get(prefix + "BASE_URL", "").strip():
            problems.append(f"{prefix}BASE_URL is set")
        if models.get(role, "").strip().lower() != DESKTOP_MODELS[role]:
            problems.append(f"the {role} model is not {DESKTOP_MODELS[role]}")
    router = models.get("router", ROUTER_MODEL).strip().lower()
    if router.removesuffix(":latest") != DESKTOP_ROUTER_MODEL:
        problems.append(f"the router model is not {DESKTOP_ROUTER_MODEL}")
    if not is_local_host(ollama_host(environ)):
        problems.append("OLLAMA_HOST is not this machine")
    if problems:
        raise ModelHostError(
            "desktop mode runs only qwen3.5:4b, gemma4:e2b and"
            f" {DESKTOP_ROUTER_MODEL} on Ollama on this machine: " + "; ".join(problems)
        )


def is_cloud(model: str, environ=os.environ) -> bool:
    """Whether a model may run off this machine (anything but the local two)."""
    listed = {
        m.strip().lower()
        for m in environ.get("INTELLIDOCS_CLOUD_MODELS", "").split(",")
    }
    name = model.strip().lower()
    local = {PRIMARY_MODEL.lower(), FALLBACK_MODEL.lower()}
    try:
        provider = providers.provider_for(model, _CONFIGURED, environ)
    except providers.ProviderConfigError:
        return True  # nowhere known: never local
    return (
        provider.preset.cloud
        or not is_local_host(provider.host)
        or not is_local_host(ollama_host(environ))
        or name not in local
        or name in listed
        or name.startswith(CLOUD_MODEL_PREFIXES)
        or name.endswith(CLOUD_TAG_SUFFIXES)
    )


def cloud_refusal(messages: list[dict]) -> str | None:
    """
    Why these messages may not go to a cloud model, or None when they may:
    text and page images go only for documents known to be synthetic, either
    marked so for the call (an eval's documents) or because the deployment
    declares every document synthetic (INTELLIDOCS_SYNTHETIC_DEPLOYMENT=1). A
    real document's text or page never goes.
    """
    if not (synthetic_only.get() or providers.synthetic_deployment()):
        return "the document is not marked synthetic"
    return None


# Model digests, looked up once per model until forget_digests(), which each
# document run and summary build calls at its start: a tag can point to new
# weights after a re-pull. A failed lookup is not kept.
_digests: dict[str, str] = {}


def forget_digests() -> None:
    """Look each model's digest up again at its next use."""
    _digests.clear()


class ModelOutputError(RuntimeError):
    """Neither model produced complete output."""


class OutputCappedError(ModelOutputError):
    """
    No model produced complete output, and at least one replied but hit the
    token cap: the content may be longer than a call can hold, which a
    caller can route on (a page not fully transcribed, a parse cut off),
    unlike every model being down.
    """


class ModelsDownError(ModelOutputError):
    """
    Every model the call tried failed with an outage (a server error, a
    timeout, a refused or dropped connection) and none replied: the server
    is at fault, not the request or the content. An eval run stops on it
    instead of scoring the document as failed.
    """


class ModelUnavailableError(ModelOutputError):
    """
    Every model the call could use is disabled by its circuit breaker
    (model_health), so none was called: the call fails at once instead of
    waiting on a server known to be failing.
    """


def model_for(role: ModelRole) -> str:
    """The configured model for a role."""
    return _MODELS[role]


def _options(max_tokens: int, stop_marker: str | None = None) -> dict:
    options = {**GENERATION_OPTIONS, "num_ctx": NUM_CTX, "num_predict": max_tokens}
    if stop_marker:
        options["stop"] = [stop_marker]
    return options


def request_of(
    max_tokens: int, *, stop_marker: str | None = None, format: dict | None = None
) -> dict:
    """What a chat() call with these arguments records as its request."""
    return {
        **_options(max_tokens, stop_marker),
        "think": False,
        "structured_output": format is not None,
    }


class PriorityGate:
    """
    Questions before everything else: while any question holds the gate,
    a call that isn't part of one waits before it starts, and before each
    model it tries (the fallback after the primary failed is another start).
    Checked only then, so a running call is never interrupted.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._questions = 0

    @contextmanager
    def question(self) -> Iterator[None]:
        with self._cond:
            self._questions += 1
        try:
            yield
        finally:
            with self._cond:
                self._questions -= 1
                self._cond.notify_all()

    @property
    def waiting(self) -> int:
        """How many questions hold the gate."""
        with self._cond:
            return self._questions

    def wait_turn(self, timeout: float | None = None) -> bool:
        """Block while a question holds the gate; False if `timeout` ran out."""
        with self._cond:
            return self._cond.wait_for(lambda: self._questions == 0, timeout)


PRIORITY = PriorityGate()
_IN_QUESTION = contextvars.ContextVar("llm_in_question", default=False)


@contextmanager
def question_priority() -> Iterator[None]:
    """Answer a question: hold the gate, and let this context's calls past it."""
    token = _IN_QUESTION.set(True)
    try:
        with PRIORITY.question():
            yield
    finally:
        _IN_QUESTION.reset(token)


def _wait_for_questions() -> None:
    """A call outside a question waits while a question is answered."""
    if _IN_QUESTION.get() or PRIORITY.waiting == 0:
        return
    started = time.monotonic()
    PRIORITY.wait_turn()
    logger.info(
        "model call waited for a question",
        extra={
            "obs": {"event": "model_call_waited", "duration_ms": _ms_since(started)}
        },
    )


# -------------------------------------------------------------------
# Stopping a run: the call in flight is cut off
# -------------------------------------------------------------------
class CallStopped(BaseException):
    """
    A person stopped the run this call belongs to, and the call was cut off.
    A BaseException, like an interrupt, so that no `except Exception` on the
    way up takes it for a model failure: it trips no breaker, goes to no
    fallback and records no model call. See docs/adr/0006-durable-traceable-runs.md.
    """


_STOP = contextvars.ContextVar("llm_stop", default=None)


@contextmanager
def stop_on(event) -> Iterator[None]:
    """Cut off this context's model calls once `event` (a threading.Event) is
    set: none starts after it, and a streamed reply stops at its next chunk."""
    token = _STOP.set(event)
    try:
        yield
    finally:
        _STOP.reset(token)


def _stopped() -> bool:
    event = _STOP.get()
    return event is not None and event.is_set()


def _check_stop() -> None:
    if _stopped():
        raise CallStopped("the run was stopped")


def chat(
    messages: list[dict],
    *,
    max_tokens: int,
    stop_marker: str | None = None,
    format: dict | None = None,
    model_role: ModelRole = "primary",
    fallback: bool = True,
) -> str:
    """
    Run `messages` on the primary model, then the fallback if needed, and
    return the reply text. With model_role="fallback" only the fallback runs;
    with fallback=False only the primary does.

    If `stop_marker` is given, the text before it is returned, and Ollama is
    asked to stop generating there (its `stop` option). `format` (a JSON
    schema) constrains the reply.
    """
    if model_role not in _MODELS:
        raise ValueError(f"unknown model role {model_role!r}")
    if model_role == "fallback" and not fallback:
        raise ValueError("a call can't start at the fallback and refuse it")
    if model_role == "fallback":
        roles = ("fallback",)
    else:
        roles = ("primary", "fallback") if fallback else ("primary",)
    options = _options(max_tokens, stop_marker)
    request = request_of(max_tokens, stop_marker=stop_marker, format=format)
    sizes = _message_sizes(messages)
    failures = []
    capped = False
    tried = False
    only_outages = True  # every model tried failed with an outage
    for role in roles:
        _check_stop()  # a stop between the primary and the fallback
        model = _MODELS[role]
        refused = cloud_refusal(messages) if is_cloud(model) else None
        if refused:
            failures.append(f"{model}: not called, {refused}")
            logger.warning(
                "cloud model %s not called",
                model,
                extra={"obs": {"event": "cloud_call_refused", "model": model,
                               "model_role": role}},
            )  # fmt: skip
            continue
        if not model_health.allow(model, role):
            wait = model_health.retry_in(model)
            failures.append(
                f"{model}: not called, disabled after repeated failures"
                + (f" (next try in {wait:.0f} s)" if wait is not None else "")
            )
            continue
        # Each model tried is a new start: a question that arrived while the
        # primary ran goes before the fallback. See
        # docs/adr/0017-questions-on-a-patients-records.md.
        _wait_for_questions()
        tried = True
        attempt = _Attempt()
        try:
            _stream(attempt, model, messages, options, format)
        except BaseException as e:
            if not isinstance(e, Exception):  # an interrupt: free a probe slot
                model_health.abandoned(model)
                raise
            _report(attempt, model, role, request, sizes, error=e)
            if not isinstance(e, MODEL_ERRORS):
                model_health.abandoned(model)
                raise
            if not is_outage(e):
                only_outages = False
                model_health.abandoned(model)
            elif model_health.failed(model, role, e):
                _breaker_switched("model_disabled", model, role)
            failures.append(f"{model}: {e}")
            # The type only: the message stays in the exception for the caller.
            logger.warning(
                "model %s failed: %s",
                model,
                type(e).__name__,
                extra={"obs": {"event": "model_failed", "model": model,
                               "model_role": role, "error_type": type(e).__name__}},
            )  # fmt: skip
            continue
        text, complete = _report(attempt, model, role, request, sizes, stop_marker)
        only_outages = False
        if model_health.succeeded(model, role):  # it answered, capped or not
            _breaker_switched("model_restored", model, role)
        if complete:
            if role == "fallback":
                logger.warning(
                    "used the fallback model %s",
                    model,
                    extra={"obs": {"event": "fallback_used", "model": model,
                                   "model_role": role}},
                )  # fmt: skip
            return text
        capped = True
        failures.append(f"{model}: output hit the {max_tokens}-token cap")
        logger.warning(
            "model %s hit the %d-token cap",
            model,
            max_tokens,
            extra={"obs": {"event": "output_capped", "model": model,
                           "model_role": role}},
        )  # fmt: skip
    if not tried:
        raise ModelUnavailableError("No model available. " + "; ".join(failures))
    if only_outages:
        raise ModelsDownError("No model could be reached. " + "; ".join(failures))
    error = OutputCappedError if capped else ModelOutputError
    raise error("No model produced complete output. " + "; ".join(failures))


@dataclass(frozen=True)
class ToolCall:
    """
    A tool call as the model sent it. `arguments` is whatever the model
    wrote, unchecked: the caller validates it against the tool's schema
    (Ollama parses it from the model's text and does not enforce the schema).
    """

    name: str
    arguments: Any


@dataclass(frozen=True)
class ToolTurn:
    """One model turn in a tool-using exchange: its text and its tool calls."""

    model: str
    model_role: ModelRole
    content: str
    tool_calls: tuple[ToolCall, ...]
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    wall_ms: int | None = None


def chat_with_tools(
    messages: list[dict],
    *,
    tools: list[dict],
    max_tokens: int,
    model_role: ModelRole = "primary",
    seed: int | None = None,
) -> ToolTurn:
    """
    One turn of a tool-using exchange on the model of `model_role` only.
    `seed` replaces the fixed seed (GENERATION_OPTIONS) for this call: the
    chat asks again after a failed check with another, since at temperature
    0 with the same seed the model tends to repeat the reply word for word.

    Unlike chat(), there is no fallback within the call: an exchange's
    earlier turns (and the tool results sent back) belong to one model, so
    the caller decides whether to start over on the other model. The cloud
    guard and the circuit breaker apply as in chat(). `tools` are Ollama's
    function specs ({"type": "function", "function": {...}}). The call is
    recorded as a ModelCall like any other, with the offered tools' names in
    its request.

    Raises ModelUnavailableError when the model is skipped (disabled or not
    allowed this content), OutputCappedError when it hit the cap, and
    ModelOutputError when it failed.
    """
    if model_role not in _MODELS:
        raise ValueError(f"unknown model role {model_role!r}")
    _check_stop()
    _wait_for_questions()
    model = _MODELS[model_role]
    options = {**GENERATION_OPTIONS, "num_ctx": NUM_CTX, "num_predict": max_tokens}
    if seed is not None:
        options["seed"] = seed
    request = {
        **options,
        "think": False,
        "structured_output": False,
        "tools": sorted(t["function"]["name"] for t in tools),
    }
    sizes = _message_sizes(messages)
    refused = cloud_refusal(messages) if is_cloud(model) else None
    if refused:
        raise ModelUnavailableError(f"{model}: not called, {refused}")
    if not model_health.allow(model, model_role):
        raise ModelUnavailableError(
            f"{model}: not called, disabled after repeated failures"
        )
    attempt = _Attempt()
    try:
        _stream(attempt, model, messages, options, None, tools)
    except BaseException as e:
        if not isinstance(e, Exception):  # an interrupt: free a probe slot
            model_health.abandoned(model)
            raise
        _report(attempt, model, model_role, request, sizes, error=e)
        if not isinstance(e, MODEL_ERRORS):
            model_health.abandoned(model)
            raise
        if not is_outage(e):
            model_health.abandoned(model)
            raise ModelOutputError(f"{model}: {type(e).__name__}") from e
        if model_health.failed(model, model_role, e):
            _breaker_switched("model_disabled", model, model_role)
        raise ModelsDownError(f"{model}: {type(e).__name__}") from e
    text, complete = _report(attempt, model, model_role, request, sizes)
    if model_health.succeeded(model, model_role):
        _breaker_switched("model_restored", model, model_role)
    if not complete:
        raise OutputCappedError(f"{model}: output hit the {max_tokens}-token cap")
    return ToolTurn(
        model,
        model_role,
        text,
        tuple(attempt.tool_calls),
        prompt_tokens=_count(attempt.done, "prompt_eval_count"),
        completion_tokens=_count(attempt.done, "eval_count"),
        wall_ms=_ms_since(attempt.started),
    )


# -------------------------------------------------------------------
# Embeddings: the router model
# -------------------------------------------------------------------
# The role the router model's calls are recorded under: it is neither model
# of the reading and parsing, and has no fallback.
ROUTER_ROLE = "router"


def require_router_local(model: str | None = None, environ=os.environ) -> None:
    """
    Raise ModelHostError unless the router model runs on Ollama on this
    machine under a name no cloud service uses. Checked before every
    embedding call, in every deployment, a synthetic one too: the router
    reads documents before anyone has decided what they are. See
    docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    name = (model or ROUTER_MODEL).strip().lower()
    listed = {
        m.strip().lower()
        for m in environ.get("INTELLIDOCS_CLOUD_MODELS", "").split(",")
        if m.strip()
    }
    if not is_local_host(ollama_host(environ)):
        raise ModelHostError("the router model must run on Ollama on this machine")
    if (
        not name
        or name in listed
        or name.startswith(CLOUD_MODEL_PREFIXES)
        or name.endswith(CLOUD_TAG_SUFFIXES)
    ):
        raise ModelHostError("the router model must be a local Ollama model")


def embed(texts: list[str], *, prompt_hash: str | None = None) -> list[list[float]]:
    """
    One vector per text from the router model (INTELLIDOCS_ROUTER_MODEL), in
    one call to Ollama on this machine. The call is recorded like any
    other, under the role `router`, with the number of texts and
    `prompt_hash` (what the caller's fixed texts hash to) in its request,
    never the texts. The router model has its own circuit breaker: while it
    is open the call raises ModelUnavailableError at once; an outage raises
    ModelsDownError and any other model error ModelOutputError. There is no
    fallback model for it.
    """
    model = ROUTER_MODEL
    require_router_local(model)
    texts = list(texts)
    if not texts:
        return []
    _check_stop()
    if not model_health.allow(model, ROUTER_ROLE):
        raise ModelUnavailableError(
            f"{model}: not called, disabled after repeated failures"
        )
    _wait_for_questions()
    request = {"task": "embed", "inputs": len(texts), "truncate": True}
    if prompt_hash is not None:
        request["prompt_hash"] = prompt_hash
    started_at, started = datetime.now(timezone.utc), time.monotonic()
    chars = sum(len(t) for t in texts)
    try:
        _check_stop()  # a stop while it waited for a question
        reply = _client.embed(model=model, input=texts, truncate=True)
        vectors = [[float(x) for x in v] for v in (reply.embeddings or [])]
        if len(vectors) != len(texts) or not all(vectors):
            raise MalformedReplyError("the reply is not one vector per text")
    except BaseException as e:
        if not isinstance(e, Exception):
            model_health.abandoned(model)
            raise
        _report_embed(model, request, chars, started_at, started, error=e)
        if not isinstance(e, MODEL_ERRORS):
            model_health.abandoned(model)
            raise
        if not is_outage(e):
            model_health.abandoned(model)
            raise ModelOutputError(f"{model}: {type(e).__name__}") from e
        if model_health.failed(model, ROUTER_ROLE, e):
            _breaker_switched("model_disabled", model, ROUTER_ROLE)
        raise ModelsDownError(f"{model} could not be reached") from e
    _report_embed(model, request, chars, started_at, started, reply=reply)
    if model_health.succeeded(model, ROUTER_ROLE):
        _breaker_switched("model_restored", model, ROUTER_ROLE)
    return vectors


def _report_embed(model, request, chars, started_at, started, reply=None, error=None):
    """Record one embedding round trip as a ModelCall: counts and timings only."""
    call = ModelCall(
        model=model,
        role=ROUTER_ROLE,
        prompt_tokens=_count(reply, "prompt_eval_count"),
        completion_tokens=None,
        complete=error is None,
        status="ok" if error is None else "failed",
        provider="ollama",
        model_digest=model_digest(model),
        request=request,
        error_type=type(error).__name__ if error is not None else None,
        total_ms=_ns_to_ms(reply, "total_duration"),
        load_ms=_ns_to_ms(reply, "load_duration"),
        wall_ms=_ms_since(started),
        input_chars=chars,
        started_at=started_at,
        ended_at=datetime.now(timezone.utc),
    )
    record_model_call(call)
    logger.info(
        "model call ended: %s %s",
        model,
        call.status,
        extra={"obs": model_calls.log_fields(call)},
    )


class _Attempt:
    """What one round trip has seen so far; filled in while it streams."""

    def __init__(self):
        self.started_at = datetime.now(timezone.utc)
        self.started = time.monotonic()
        self.first_token_ms: int | None = None
        self.raw = ""  # everything streamed, before cutting at a stop marker
        self.done = None  # the final chunk, which carries counts and timings
        self.tool_calls: list[ToolCall] = []  # gathered from every chunk


def _stream(attempt, model, messages, options, format, tools=None):
    """
    Read the whole streamed reply into `attempt`, up to Ollama's final
    chunk: only that chunk carries the token counts and timings, so the
    stream is read to the end even after a stop marker appears. Nothing is
    printed: the reply holds case data, which never goes to the console.
    With `tools`, Ollama may send tool calls in any chunk; all are kept.

    A stop (stop_on) is read before the request and after every chunk: once
    it is set, the stream is closed, which drops the connection, and
    CallStopped is raised.
    """
    _check_stop()  # a stop while it waited for a question
    extra = {"format": format} if format is not None else {}
    if tools is not None:
        extra["tools"] = tools
    chunks = _chunks(
        _client.chat(
            model=model,
            messages=messages,
            stream=True,
            think=False,
            options=options,
            **extra,
        )
    )
    for chunk in chunks:
        if _stopped():
            chunks.close()
            raise CallStopped("the run was stopped")
        token = chunk.message.content or ""
        calls = getattr(chunk.message, "tool_calls", None) or []
        if (token or calls) and attempt.first_token_ms is None:
            attempt.first_token_ms = _ms_since(attempt.started)
        attempt.raw += token
        attempt.tool_calls.extend(
            ToolCall(name=c.function.name, arguments=c.function.arguments)
            for c in calls
        )
        if chunk.done:
            attempt.done = chunk
    if attempt.done is None:
        # A stream that just stops is never taken as a whole reply.
        raise IncompleteReplyError("the reply ended without its final chunk")


def _chunks(stream):
    """
    The stream's chunks. One the client can't decode is a server failure,
    so the request can fall back; its text (which may quote the document)
    stays out of the error. Closing this closes the client's stream too.
    """
    stream = iter(stream)
    try:
        while True:
            try:
                chunk = next(stream)
            except StopIteration:
                return
            except (json.JSONDecodeError, UnicodeDecodeError, ValidationError) as e:
                raise MalformedReplyError(
                    f"a chunk of the reply can't be read ({type(e).__name__})"
                ) from None
            yield chunk
    finally:
        close = getattr(stream, "close", None)
        if close is not None:
            close()


def _breaker_switched(event: str, model: str, role: str) -> None:
    """The breaker switched `model` off or on during this call: note it on the run."""
    record_breaker_switch(event, model, role)


def _report(attempt, model, role, request, sizes, stop_marker=None, error=None):
    """
    Record the round trip as a ModelCall and return (text, complete): the
    reply cut at the stop marker (if it appeared) and stripped, and whether
    it is usable (not capped). A reply that contains the marker is complete
    even if generation then ran on to the cap, as before Ollama's `stop`
    option was sent.
    """
    wall_ms = _ms_since(attempt.started)
    ended_at = datetime.now(timezone.utc)
    done = attempt.done if error is None else None
    done_reason = getattr(done, "done_reason", None)
    raw = attempt.raw
    after_stop = 0
    if error is not None:
        text, complete, status = "", False, "failed"
    elif stop_marker and stop_marker in raw:
        text, rest = raw.split(stop_marker, 1)
        text, complete, status = text.strip(), True, "stopped"
        after_stop = len("".join(rest.split()))
    else:
        text, complete = raw.strip(), done_reason != "length"
        # Ollama trims a matched stop string and ends with done_reason
        # "stop", the same as the model's own end: "stopped" covers both.
        status = "capped" if not complete else "stopped" if stop_marker else "ok"
    input_tokens = _count(done, "prompt_eval_count")
    num_ctx, num_predict = request["num_ctx"], request["num_predict"]
    call = ModelCall(
        model=model,
        role=role,
        prompt_tokens=input_tokens,
        completion_tokens=_count(done, "eval_count"),
        complete=complete,
        status=status,
        provider=provider_name(model),
        model_digest=model_digest(model),
        request=request,
        done_reason=done_reason,
        error_type=type(error).__name__ if error is not None else None,
        total_ms=_ns_to_ms(done, "total_duration"),
        load_ms=_ns_to_ms(done, "load_duration"),
        prompt_eval_ms=_ns_to_ms(done, "prompt_eval_duration"),
        eval_ms=_ns_to_ms(done, "eval_duration"),
        first_token_ms=attempt.first_token_ms,
        wall_ms=wall_ms,
        input_chars=sizes.chars,
        output_chars=len(raw),
        image_count=len(sizes.images),
        image_pixels=sizes.images,
        prompt_truncated=prompt_truncated(input_tokens, num_ctx, num_predict),
        after_stop_chars=after_stop,
        started_at=attempt.started_at,
        ended_at=ended_at,
    )
    record_model_call(call)
    logger.info(
        "model call ended: %s %s",
        model,
        status,
        extra={"obs": model_calls.log_fields(call)},
    )
    return text, complete


def prompt_truncated(
    input_tokens: int | None, num_ctx: int, num_predict: int
) -> bool | None:
    """
    A heuristic: True when the prompt left less room than num_predict in
    the context window. Ollama is believed to cut an over-long prompt and
    say so only in its server log, so a cut prompt shows up as a count close
    to num_ctx; a prompt this long also leaves the reply no room to reach
    num_predict. None without a count.
    """
    if input_tokens is None:
        return None
    return input_tokens >= num_ctx - num_predict


def installed_models() -> dict[str, str] | None:
    """
    Every model Ollama has, name to digest, or None when Ollama can't be
    reached. For the desktop's About page; model calls use model_digest.
    """
    try:
        return {(m.model or ""): (m.digest or "") for m in _client.list().models}
    except Exception as e:
        logger.warning(
            "could not list the installed models: %s",
            type(e).__name__,
            extra={"obs": {"event": "model_list_failed",
                           "error_type": type(e).__name__}},
        )  # fmt: skip
        return None


def model_digest(model: str) -> str | None:
    """
    The digest of the weights a model tag points to, from Ollama's model
    list, looked up once per model per run (see forget_digests). Never fails
    a model call: any error leaves it None.
    """
    if model in _digests:
        return _digests[model]
    digest = None
    try:
        for entry in _client.list().models:
            name = entry.model or ""
            if name == model or name == f"{model}:latest":
                digest = entry.digest
                break
    except Exception as e:
        logger.warning(
            "could not look up the digest of %s: %s",
            model,
            type(e).__name__,
            extra={"obs": {"event": "model_digest_failed", "model": model,
                           "error_type": type(e).__name__}},
        )  # fmt: skip
    if digest is not None:
        _digests[model] = digest
    return digest


# -------------------------------------------------------------------
# Sizes of what was sent: characters and image pixels, no content
# -------------------------------------------------------------------
class _Sizes:
    def __init__(self, chars: int, images: tuple):
        self.chars = chars
        self.images = images  # (width, height) or None per image


def _message_sizes(messages: list[dict]) -> _Sizes:
    chars = 0
    images = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            chars += len(content)
        for image in message.get("images") or ():
            images.append(image_size(image))
    return _Sizes(chars, tuple(images))


def image_size(image) -> tuple[int, int] | None:
    """
    (width, height) of a PNG or JPEG image given as Ollama accepts it:
    bytes, a path, a base64 string or an ollama.Image. Reads only the
    header; None for anything it doesn't recognise.
    """
    if isinstance(image, ollama.Image):
        image = image.value
    try:
        if isinstance(image, Path):
            data = image.read_bytes()
        elif isinstance(image, str):
            path = Path(image) if len(image) < 1024 else None
            if path is not None and path.is_file():
                data = path.read_bytes()
            else:
                data = base64.b64decode(image[:65536], validate=False)
        else:
            data = bytes(image)
    except (OSError, ValueError, TypeError, binascii.Error):
        return None
    return _png_size(data) or _jpeg_size(data)


def _png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    return None


# JPEG start-of-frame markers (baseline, progressive, ...), which carry the size.
_SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD,
                0xCE, 0xCF}  # fmt: skip


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 <= len(data):
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:  # padding
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # no length field
            i += 2
            continue
        (length,) = struct.unpack(">H", data[i + 2 : i + 4])
        if marker in _SOF_MARKERS:
            height, width = struct.unpack(">HH", data[i + 5 : i + 9])
            return width, height
        i += 2 + length
    return None


# -------------------------------------------------------------------
# Units
# -------------------------------------------------------------------
def _count(done, name: str) -> int | None:
    value = getattr(done, name, None)
    return value if isinstance(value, int) else None


def _ns_to_ms(done, name: str) -> int | None:
    """Ollama's durations are in nanoseconds."""
    value = getattr(done, name, None)
    return round(value / 1_000_000) if isinstance(value, int) else None


def _ms_since(start: float) -> int:
    return round((time.monotonic() - start) * 1000)
