"""
The router's cascade (pipeline/route.py) and the routing fault check
(evals/routing_faultcheck.py): the gate holds at its committed baseline, and
fails on a wrong rule decision, a missed join and a drop below the baseline.
"""

import json

from evals import routing_faultcheck as fc
from observability.decisions import Evidence
from pipeline import route
from pipeline.route import PageText, RouteDecision, RouteInput, RuleEvidence


def says(domain: str, word: str):
    """A fake pack rule: a score of 6 when the word is in the text."""

    def rule(text: str) -> RuleEvidence:
        if word.lower() in text.lower():
            return RuleEvidence((f"{domain}.has_{word.lower()}",), 6.0)
        return RuleEvidence()

    return rule


def doc(*pages: str) -> RouteInput:
    return RouteInput(tuple(PageText(tuple(p.split("\n"))) for p in pages))


# The cascade -------------------------------------------------------------
def test_with_no_rules_every_document_waits_for_a_person():
    decision = route.decide(doc("anything at all"), rules={})
    assert (decision.outcome, decision.decided_by) == ("undecided", None)
    assert decision.deferred


def test_a_rule_decides_when_one_domain_clears_the_threshold_alone():
    rules = {"medical": says("medical", "Haemoglobin"),
             "finance": says("finance", "GSTIN")}  # fmt: skip
    decision = route.decide(doc("Haemoglobin 13.2"), rules=rules)
    assert (decision.outcome, decision.decided_by) == ("medical", "rule")
    assert decision.evidence.rules == ("medical.has_haemoglobin",)
    both = route.decide(doc("Haemoglobin and GSTIN"), rules=rules)
    assert both.outcome == "undecided"


def test_pages_decided_for_different_domains_make_the_document_mixed():
    rules = {"medical": says("medical", "Haemoglobin"),
             "finance": says("finance", "GSTIN")}  # fmt: skip
    decision = route.decide(doc("Haemoglobin 13.2", "GSTIN 27AB"), rules=rules)
    assert (decision.outcome, decision.decided_by) == ("mixed", "rule")
    assert [p.outcome for p in decision.evidence.pages] == ["medical", "finance"]


def test_the_embedding_step_answers_only_when_the_rules_do_not():
    answer = RouteDecision("finance", "model", Evidence(margin=0.2))
    seen = []

    def embed(text):
        seen.append(text)
        return answer

    placed = route.decide(doc("a bill"), rules={}, embed=embed)
    assert (placed.outcome, placed.decided_by) == ("finance", "model")
    # The model's evidence keeps what the rules found alongside it.
    assert placed.evidence.margin == 0.2
    assert placed.evidence.rules_outcome == "undecided"
    assert [p.page for p in placed.evidence.pages] == [1]
    rules = {"medical": says("medical", "Haemoglobin")}
    ruled = route.decide(doc("Haemoglobin"), rules=rules, embed=embed)
    assert ruled.decided_by == "rule" and seen == ["a bill"]
    nothing = route.decide(doc("a bill"), rules={}, embed=lambda text: None)
    assert nothing.outcome == "undecided"


def test_a_page_reads_its_text_layer_when_it_has_one():
    assert PageText(("from the lines",), "from the layer").text() == "from the layer"
    assert PageText(("from the lines",), "  \n").text() == "from the lines"


# The fault check ----------------------------------------------------------
def test_the_gate_holds_at_the_committed_baseline():
    assert fc.main([]) == 0


def test_the_recorded_gate_is_on():
    """Every document behind the recorded replays is decided by rule."""
    assert fc.RECORDED_GATE is True
    summary = fc.run().summary()
    assert summary["recorded"]["rule_right"] == summary["recorded"]["documents"]


def test_the_baseline_is_this_run():
    baseline = json.loads(fc.BASELINE.read_text(encoding="utf-8"))
    assert fc.run().summary() == baseline


def test_a_wrong_rule_decision_fails_the_gate():
    report = fc.run(rules={"finance": lambda text: RuleEvidence(("finance.x",), 5.0)})
    reasons = fc.gate(report, {})
    assert any(r.startswith("rule_wrong:") for r in reasons)


def test_a_missed_join_fails_the_gate():
    docs = tuple(d for d in fc.load() if d.id in ("d01", "i01"))
    always = {"medical": lambda text: RuleEvidence(("medical.x",), 5.0)}
    # Only the joined runs: d01 alone is right; i01 alone is wrong, so look
    # for the join's own reason.
    reasons = fc.gate(fc.run(docs, rules=always), {})
    assert any(r == "mixed_missed: i01+d01" for r in reasons)


def test_a_drop_in_rule_coverage_fails_the_gate():
    docs = tuple(d for d in fc.load() if d.id == "d01")
    report = fc.run(docs, rules={})
    baseline = {"clean": {"medical/lab_report": {"documents": 1, "rule_right": 1}}}
    assert fc.gate(report, baseline, recorded_gate=False) == [
        "clean medical/lab_report: rule coverage 0/1 below the baseline 1/1"
    ]
    # With the recorded gate on (the default), d01 is named as well.
    assert "recorded d01: deferred, not decided by rule" in fc.gate(report, baseline)


def test_the_recorded_gate_names_each_document_not_decided_by_rule():
    docs = tuple(d for d in fc.load() if d.id in ("d01", "r11"))
    reasons = fc.gate(fc.run(docs, rules={}), {}, recorded_gate=True)
    assert reasons == ["recorded d01: deferred, not decided by rule"]


def test_faults_change_what_the_router_reads():
    page = PageText(("# Lab", "Patient Name: Mr. Om", "", "## CBC", "| a | b |"),
                    "Lab\nPatient Name: Mr. Om\nCBC\n")  # fmt: skip
    dropped = fc.header_dropped(page)
    assert dropped.lines[0] == "## CBC" and dropped.text_layer == "CBC\n"
    misread = fc.ocr_misreads(page)
    assert "0m" in misread.text_layer or "0rn" in misread.text_layer
    assert fc.garbled("Ab 12").count(" ") == 1 and not any(
        c.isalnum() for c in fc.garbled("Ab 12")
    )
    cut = fc.truncated((page,) * 200)
    assert sum(len(p.text()) for p in cut) <= fc.TRUNCATE_AT
