"""
The routing eval (evals/routing_eval.py) with a fake router model and
made-up vectors: each way a run can end, the two sets kept apart, a
recording that replays to the same decisions, and what stops a run.
"""

import json
from types import SimpleNamespace

import httpx
import pytest

import config
import llm
from evals import routing_eval as ev
from pipeline import route
from pipeline.route import PageText, RouteInput

DOMAINS = ("finance", "medical", "other")
BILL = "TAX INVOICE\nInvoice No: 12\nTotal: Rs. 500.00\nCGST 9%"


def vector(finance=0.0, medical=0.0, other=0.0) -> list[float]:
    return [finance, medical, other, 0.25]


# What the fake model gives each document's text, by a word in it.
VECTORS = {
    "alpha": vector(medical=1.0),
    "beta": vector(other=1.0),
    "gamma": vector(finance=0.71, medical=0.7),  # too close to call
}


class Model:
    """A router model with a vector per text: an example's own domain's, a
    document's by its word. `down_after` embeddings it stops answering."""

    def __init__(self, vectors=VECTORS, down_after=None, installed=True):
        self.vectors = vectors
        self.down_after = down_after
        self.installed = installed
        self.calls = []
        self.owner = {
            text: vector(**{domain: 1.0})
            for domain, texts in route.load_examples().items()
            for text in texts
        }

    def list(self):
        name = f"{config.ROUTER_MODEL}:latest"
        models = [SimpleNamespace(model=name, digest="sha256:" + "ab" * 32)]
        return SimpleNamespace(models=models if self.installed else [])

    def embed(self, *, model, input, truncate=True, **kwargs):
        if self.down_after is not None and len(self.calls) >= self.down_after:
            raise httpx.ConnectError("refused")
        self.calls.append(list(input))
        return SimpleNamespace(embeddings=[self.of(t) for t in input])

    def of(self, text):
        if text in self.owner:
            return self.owner[text]
        return next(v for word, v in self.vectors.items() if word in text)


def case(set_name, case_id, expected, text) -> ev.Case:
    return ev.Case(
        set_name, case_id, "clean", expected, RouteInput((PageText((text,)),))
    )


CASES = [
    case(ev.ROUTING, "a", "finance", BILL + "\nalpha"),
    case(ev.ROUTING, "b", "medical", "alpha letterhead"),
    case(ev.ROUTING, "c", "other", "gamma words"),
    case(ev.HELDOUT, "h1", "medical", "beta words"),
    case(ev.HELDOUT, "h2", "other", BILL + "\nbeta"),
]


@pytest.fixture
def evaluate(monkeypatch, tmp_path):
    """Runs the command on CASES (or others) with a fake model."""

    def go(*argv, model=None, cases=CASES) -> int:
        monkeypatch.setattr(ev, "build_cases", lambda: list(cases))
        if model is not None:
            monkeypatch.setattr(llm, "_client", model)
        return ev.main(
            [*argv, "--cassettes", str(tmp_path / "cassettes"),
             "--reports", str(tmp_path / "reports"), "--label", "t"]
        )  # fmt: skip

    return go


def outcomes(results) -> dict[str, str]:
    return {r.case.id: r.outcome for r in results}


WANTED = {
    "a": ev.RIGHT_RULE,
    "b": ev.RIGHT_MODEL,
    "c": ev.LEFT,
    "h1": ev.WRONG_MODEL,
    "h2": ev.WRONG_RULE,
}


# -------------------------------------------------------------------
# The sets
# -------------------------------------------------------------------
def test_the_cases_are_the_single_domain_runs_and_the_held_out_documents():
    routing, heldout = ev.routing_cases(), ev.heldout_cases()
    assert len(routing) == 399 and len(heldout) == 30
    ids = [c.id for c in routing + heldout]
    assert len(set(ids)) == len(ids)
    assert {c.expected for c in routing} == {c.expected for c in heldout}
    assert {c.expected for c in heldout} == set(DOMAINS)
    assert {c.fault for c in heldout} == {"clean"}
    assert all(c.input.text().strip() for c in heldout)


# -------------------------------------------------------------------
# The outcomes
# -------------------------------------------------------------------
def test_each_way_a_run_ends():
    with ev.model_client(Model()):
        results = ev.run(CASES, ev.answering(route.ModelEmbedder()))
    assert outcomes(results) == WANTED


def test_a_document_found_mixed_is_left_to_a_person():
    mixed = route.RouteDecision(route.MIXED, route.RULE)
    assert ev.outcome_of("medical", mixed) == ev.LEFT


def test_the_two_sets_are_reported_apart():
    with ev.model_client(Model()):
        results = ev.run(CASES, ev.answering(route.ModelEmbedder()))
    routing = ev.set_text(results, ev.ROUTING)
    heldout = ev.set_text(results, ev.HELDOUT)
    assert routing.startswith("Routing set: 3 runs")
    assert "| all | 2/3 (" in routing and "wrong_by" not in routing
    assert heldout.startswith("Held-out set: 2 runs")
    assert "| all | 0/2 (" in heldout and "95% CI" in heldout
    assert "wrong_by_rule: h2 expected other, given finance" in heldout
    assert "wrong_by_model: h1 expected medical, given other" in heldout


def test_the_models_client_and_vectors_are_put_back():
    before = llm._client
    route._VECTORS["of another model"] = {}
    with pytest.raises(RuntimeError), ev.model_client(Model()):
        assert route._VECTORS == {}
        raise RuntimeError
    assert llm._client is before and route._VECTORS == {}


# -------------------------------------------------------------------
# Without a mode
# -------------------------------------------------------------------
def test_the_rules_alone_ask_no_model(evaluate, capsys, model_client):
    assert evaluate() == 0
    assert model_client.embed_calls == []
    out = capsys.readouterr().out
    # The examples in one call, the three runs the rules leave, then all five.
    assert "the 3 runs the rules leave" in out and "9 calls" in out


# -------------------------------------------------------------------
# Live, then replayed
# -------------------------------------------------------------------
def test_a_recording_replays_to_the_same_decisions(
    evaluate, capsys, tmp_path, model_client
):
    model = Model()
    assert evaluate("--live", model=model) == 0
    live = capsys.readouterr().out
    # One call for the examples, one per run the rules leave, then each run.
    assert len(model.calls) == 1 + 3 + 5
    [path] = (tmp_path / "cassettes").iterdir()
    assert path.name == "all-minilm.json"
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    assert len(entries) == 4  # the margin table's calls are not recorded
    assert {e["digest"] for e in entries} == {"sha256:" + "ab" * 32}

    asked = len(model.calls)
    assert evaluate("--replay") == 0  # the held-out errors are not gated
    replayed = capsys.readouterr().out
    assert len(model.calls) == asked
    for name in ev.TITLES.values():
        table = live[live.index(name) :].split("\n\n")[0]
        assert table in replayed
    assert "PASSED" in replayed


def test_the_report_holds_scores_and_no_text(evaluate, capsys, tmp_path):
    assert evaluate("--live", model=Model()) == 0
    text = (tmp_path / "reports" / "t.json").read_text(encoding="utf-8")
    report = json.loads(text)
    assert [r["id"] for r in report["runs"]] == [c.id for c in CASES]
    for row, c in zip(report["runs"], CASES):
        assert set(row) == {"set", "id", "fault", "expected", "outcome", "scores"}
        assert row["expected"] == c.expected and set(row["scores"]) == set(DOMAINS)
        assert all(v == round(v, 4) for v in row["scores"].values())
    for word in ("TAX INVOICE", "alpha", "beta", "gamma", "letterhead"):
        assert word not in text
    assert (report["floor"], report["margin"]) == (0.20, 0.10)


def test_a_miss_exits_2(evaluate, capsys):
    assert evaluate("--live", model=Model()) == 0
    changed = [*CASES, case(ev.HELDOUT, "h3", "other", "beta, worded anew")]
    assert evaluate("--replay", cases=changed) == 2
    assert "re-record" in capsys.readouterr().err


def test_a_wrong_decision_by_the_model_on_the_routing_set_exits_1(evaluate, capsys):
    cases = [*CASES, case(ev.ROUTING, "d", "medical", "beta on its own")]
    assert evaluate("--live", model=Model(), cases=cases) == 0  # live measures
    assert evaluate("--replay", cases=cases) == 1
    assert "FAILED: 1 wrong" in capsys.readouterr().out


# In the examples' call, in the cascade, and in the margin table's calls.
@pytest.mark.parametrize("down_after", [0, 2, 6])
def test_an_outage_stops_the_run_and_saves_nothing(
    evaluate, capsys, tmp_path, down_after
):
    model = Model(down_after=down_after)
    assert evaluate("--live", model=model) == 3
    captured = capsys.readouterr()
    assert "nothing was saved" in captured.err and "Held-out" not in captured.out
    assert list(tmp_path.iterdir()) == []
    assert llm._client is model


def test_a_model_that_is_not_installed_is_not_asked(evaluate, capsys, tmp_path):
    model = Model(installed=False)
    assert evaluate("--live", model=model) == 2
    assert model.calls == [] and list(tmp_path.iterdir()) == []


def test_with_nothing_recorded_a_replay_says_so_and_passes(evaluate, capsys):
    assert evaluate("--replay") == 0
    assert "no cassette yet" in capsys.readouterr().out


# -------------------------------------------------------------------
# The margin table
# -------------------------------------------------------------------
def row(case_id, expected, outcome=ev.LEFT, **scores) -> dict:
    return {
        "set": ev.ROUTING, "id": case_id, "fault": "clean", "expected": expected,
        "outcome": outcome, "scores": scores,
    }  # fmt: skip


ROWS = [
    row("right", "medical", medical=0.5, finance=0.35, other=0.1),  # leads by 0.15
    row("wrong", "other", medical=0.46, finance=0.2, other=0.4),  # wrong by 0.06
    row("low", "finance", medical=0.0, finance=0.15, other=0.0),  # under the floor
    row("rule", "finance", ev.RIGHT_RULE, medical=0.4, finance=0.32, other=0.1),
]


def test_what_a_margin_would_decide():
    assert ev.at_margin(ROWS[:3], 0.0, 0.2) == (1, 1)
    assert ev.at_margin(ROWS[:3], 0.06, 0.2) == (1, 1)  # a lead of the margin counts
    assert ev.at_margin(ROWS[:3], 0.08, 0.2) == (1, 0)
    assert ev.at_margin(ROWS[:3], 0.16, 0.2) == (0, 0)
    assert ev.at_margin(ROWS[:3], 0.0, 0.0) == (2, 1)


def test_the_largest_lead_of_a_wrong_first_choice():
    assert ev.largest_wrong_lead(ROWS) == (0.08, "rule")
    assert ev.largest_wrong_lead(ROWS[:1]) is None
    text = ev.margin_text(ROWS, 0.2)
    assert "largest lead of a wrong first choice: 0.0800 (rule)" in text
    assert "Left by the rules (3)" in text and "Every run (4)" in text
    assert "| 0.00 | 1, 1 | 1, 2 |" in text and "| 0.10 | 1, 0 | 1, 0 |" in text
    assert "Held-out" not in text


def test_the_thresholds_are_the_measured_ones():
    """The eval reports on them; only a person changes them."""
    assert route.THRESHOLDS == {"all-minilm": route.Thresholds(floor=0.20, margin=0.10)}
