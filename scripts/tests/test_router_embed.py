"""
The router's embedding step: llm.embed (the router model on local Ollama
only, recorded under the role `router`, its own circuit breaker), the
embedding decision in pipeline/route.py (examples, scores, floor and
margin), and the cassette clients' embed (a replay with no recording
raises).
"""

import httpx
import ollama
import pytest

import config
import llm
import model_health
from evals.cassettes import Cassette, CassetteMiss, RecordingClient, ReplayClient
from observability.context import model_call_sink
from pipeline import route
from pipeline.route import PageText, RouteInput, RuleEvidence

MODEL = config.ROUTER_MODEL
DOMAINS = ("finance", "medical", "other")


def unit(domain: str) -> list[float]:
    return [1.0 if d == domain else 0.0 for d in DOMAINS]


def by_domain(document_vector):
    """Vectors for a batch: each example its domain's axis, the document its own."""
    owner = {
        route.task_prefix(MODEL) + t: d
        for d, texts in route.load_examples().items()
        for t in texts
    }

    def answer(texts):
        return [unit(owner[t]) if t in owner else document_vector for t in texts]

    return answer


@pytest.fixture
def calls():
    found = []
    token = model_call_sink.set(found.append)
    yield found
    model_call_sink.reset(token)


# -------------------------------------------------------------------
# llm.embed
# -------------------------------------------------------------------
def test_embed_returns_a_vector_per_text_and_records_the_call(model_client, calls):
    model_client.embeddings = [lambda texts: [[0.5, 0.5] for _ in texts]]
    vectors = llm.embed(["one text", "another"], prompt_hash="abc")
    assert vectors == [[0.5, 0.5], [0.5, 0.5]]
    (call,) = calls
    assert (call.model, call.role, call.status) == (MODEL, "router", "ok")
    # Counts and the hash only: never the texts.
    assert call.request == {"task": "embed", "inputs": 2, "truncate": True,
                            "prompt_hash": "abc"}  # fmt: skip
    assert call.input_chars == len("one text") + len("another")
    assert "one text" not in repr(call.request)


@pytest.mark.parametrize("host", ["http://10.0.0.5:11434", "https://ollama.example"])
def test_embed_refuses_a_model_off_this_machine(model_client, monkeypatch, host):
    monkeypatch.setenv("OLLAMA_HOST", host)
    with pytest.raises(llm.ModelHostError):
        llm.embed(["text"])
    assert model_client.embed_calls == []


@pytest.mark.parametrize("name", ["gemini-embedding", "nomic-embed-text:cloud"])
def test_embed_refuses_a_cloud_model_even_in_a_synthetic_deployment(
    model_client, monkeypatch, name
):
    monkeypatch.setenv("INTELLIDOCS_SYNTHETIC_DEPLOYMENT", "1")
    monkeypatch.setattr(llm, "ROUTER_MODEL", name)
    with pytest.raises(llm.ModelHostError):
        llm.embed(["text"])
    assert model_client.embed_calls == []


def test_an_outage_counts_toward_the_router_model_s_own_breaker(model_client, calls):
    down = httpx.ConnectError("refused")
    model_client.embeddings = [down] * model_health.FAILURES
    for _ in range(model_health.FAILURES):
        with pytest.raises(llm.ModelsDownError):
            llm.embed(["text"])
    assert [c.status for c in calls] == ["failed"] * model_health.FAILURES
    with pytest.raises(llm.ModelUnavailableError):
        llm.embed(["text"])
    assert len(model_client.embed_calls) == model_health.FAILURES
    # The reading models' breakers are untouched.
    assert model_health.allow(llm.PRIMARY_MODEL, "primary")


def test_a_missing_router_model_is_no_answer_and_no_outage(model_client):
    model_client.embeddings = [ollama.ResponseError("model not found", 404)]
    with pytest.raises(llm.ModelOutputError) as raised:
        llm.embed(["text"])
    assert not isinstance(raised.value, llm.ModelsDownError)


# -------------------------------------------------------------------
# The embedding decision
# -------------------------------------------------------------------
def test_scores_are_the_mean_of_each_domain_s_nearest_examples():
    examples = {"a": [[1.0, 0.0], [0.0, 1.0]], "b": [[0.0, 1.0]]}
    scores = route.domain_scores([1.0, 0.0], examples, k=2)
    assert scores == {"a": pytest.approx(0.5), "b": pytest.approx(0.0)}


def test_the_floor_and_the_margin_both_hold():
    assert route.by_embedding({"a": 0.8, "b": 0.5}, floor=0.6, margin=0.2) == (
        "a", pytest.approx(0.3)
    )  # fmt: skip
    assert route.by_embedding({"a": 0.8, "b": 0.7}, floor=0.6, margin=0.2)[0] is None
    assert route.by_embedding({"a": 0.5, "b": 0.1}, floor=0.6, margin=0.2)[0] is None


def test_the_configured_router_model_is_the_measured_one():
    assert route.thresholds_for(config.ROUTER_MODEL) is not None
    assert route.thresholds_for(f"{config.ROUTER_MODEL}:latest") is not None
    assert config.ROUTER_MODEL == llm.DESKTOP_ROUTER_MODEL


def test_a_model_never_measured_keeps_its_scores_but_never_decides(
    model_client, monkeypatch
):
    monkeypatch.setattr(config, "ROUTER_MODEL", "nomic-embed-text")
    monkeypatch.setattr(llm, "ROUTER_MODEL", "nomic-embed-text")
    model_client.embeddings = [lambda texts: [unit("finance") for _ in texts]] * 2
    answer = route.ModelEmbedder()("a shop's slip")
    assert (answer.outcome, answer.decided_by) == ("undecided", None)
    assert answer.evidence.model == "nomic-embed-text"
    assert answer.evidence.floor is None and answer.evidence.margin_threshold is None
    assert answer.evidence.scores["finance"] == pytest.approx(1.0)


def test_every_domain_has_examples_and_none_is_empty():
    examples = route.load_examples()
    assert set(examples) == {"medical", "finance", "other"}
    assert all(len(texts) >= 5 for texts in examples.values())


def test_the_model_decides_above_the_margin(model_client):
    model_client.embeddings = [by_domain(unit("finance")), by_domain(unit("finance"))]
    answer = route.ModelEmbedder()("a shop's slip")
    assert (answer.outcome, answer.decided_by) == ("finance", "model")
    ev = answer.evidence
    held = route.thresholds_for(MODEL)
    assert ev.model == MODEL and ev.margin >= held.margin
    assert ev.floor == held.floor and ev.margin_threshold == held.margin
    assert ev.examples_hash == route.examples_hash(
        route.load_examples(), route.task_prefix(MODEL)
    )
    # The examples, then the document: its first EMBED_CHARS characters.
    assert len(model_client.embed_calls) == 2
    assert model_client.embed_calls[1] == [route.task_prefix(MODEL) + "a shop's slip"]


def test_below_the_margin_the_document_waits_with_the_model_s_scores(model_client):
    even = [1.0, 1.0, 1.0]
    model_client.embeddings = [by_domain(even), by_domain(even)]
    answer = route.ModelEmbedder()("x" * 5000)
    assert (answer.outcome, answer.decided_by) == ("undecided", None)
    assert answer.evidence.model == MODEL
    assert (
        len(model_client.embed_calls[1][0])
        == len(route.task_prefix(MODEL)) + route.EMBED_CHARS
    )


def test_the_examples_are_embedded_once(model_client):
    model_client.embeddings = [by_domain(unit("other"))] * 3
    embedder = route.ModelEmbedder()
    embedder("first")
    embedder("second")
    assert len(model_client.embed_calls) == 3  # examples once, two documents


def test_a_router_model_that_cannot_answer_leaves_the_document_to_a_person(
    model_client,
):
    model_client.embeddings = [ollama.ResponseError("model not found", 404)]
    assert route.ModelEmbedder()("text") is None


def test_the_cascade_asks_the_model_only_when_the_rules_defer(model_client):
    asked = []

    def embed(text):
        asked.append(text)
        return route.RouteDecision("other", route.MODEL, route.Evidence(model=MODEL))

    letter = RouteInput((PageText(("Dear parents,",)),))
    rules = {"medical": lambda t: RuleEvidence(), "finance": lambda t: RuleEvidence()}
    found = route.decide(letter, rules=rules, embed=embed)
    assert (found.outcome, found.decided_by) == ("other", "model")
    assert found.evidence.rules_outcome == "undecided"
    assert asked == ["Dear parents,"]

    strong = {"medical": lambda t: RuleEvidence(("medical.x",), 9.0),
              "finance": lambda t: RuleEvidence()}  # fmt: skip
    asked.clear()
    assert route.decide(letter, rules=strong, embed=embed).decided_by == "rule"
    assert asked == []


# -------------------------------------------------------------------
# Cassettes
# -------------------------------------------------------------------
def test_an_embedding_is_recorded_and_replayed(model_client):
    model_client.embeddings = [lambda texts: [[0.25, 0.75] for _ in texts]]
    cassette = Cassette()
    recorded = RecordingClient(model_client, cassette).embed(model=MODEL, input=["a"])
    assert recorded.embeddings == [[0.25, 0.75]]
    (entry,) = cassette.entries
    assert entry.embeddings == [[0.25, 0.75]] and entry.reply == ""
    replayed = ReplayClient(cassette).embed(model=MODEL, input=["a"])
    assert replayed.embeddings == [[0.25, 0.75]]


def test_a_replay_with_no_recorded_embedding_raises():
    with pytest.raises(CassetteMiss):
        ReplayClient(Cassette()).embed(model=MODEL, input=["a"])


def test_a_replayed_embedding_request_through_llm_raises_not_falls_back(
    monkeypatch,
):
    monkeypatch.setattr(llm, "_client", ReplayClient(Cassette()))
    with pytest.raises(CassetteMiss):
        route.ModelEmbedder()("a letter")


def test_a_chat_entry_is_stored_as_before():
    from evals.cassettes import Entry

    entry = Entry("m", None, "r", "p", "i", "o", "reply", "stop")
    assert "embeddings" not in entry.as_dict()
