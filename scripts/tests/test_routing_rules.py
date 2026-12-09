"""
The packs' routing rules (domains/<pack>/routing.py) through the router:
each kind of document goes where it belongs, a bill that names medicines,
tests or procedures goes to finance, and every rule name is one the
decision trail accepts.
"""

import pytest

import domains
from evals import routing_faultcheck as fc
from observability.decisions import Evidence
from pipeline import route
from pipeline.route import PageText, RouteInput

DOCS = {d.id: d for d in fc.load()}


def decided(doc_id: str) -> route.RouteDecision:
    return route.decide(RouteInput(DOCS[doc_id].pages))


def test_every_pack_offers_routing_rules_named_for_its_domain():
    for name, pack in domains.packs().items():
        found = pack.routing_rules("")
        assert found.rules == () and found.score == 0
    for module in ("domains.medical.routing", "domains.finance.routing"):
        rules = __import__(module, fromlist=["RULES"]).RULES
        names = [r.name for r in rules]
        assert len(names) == len(set(names))
        domain = module.split(".")[1]
        assert all(n.startswith(f"{domain}.") for n in names)
        Evidence(rules=tuple(names))  # the trail accepts every name


@pytest.mark.parametrize("doc_id", ["r01", "r02"])
def test_a_pharmacy_bill_goes_to_finance_though_it_names_medicines(doc_id):
    d = decided(doc_id)
    assert (d.outcome, d.decided_by) == ("finance", "rule")
    assert "medical.dosage_form" in d.evidence.rules


@pytest.mark.parametrize(
    "doc_id, domain",
    [("r03", "finance"), ("r04", "finance"), ("r05", "finance"), ("r06", "finance"),
     ("r07", "medical"), ("r08", "medical"), ("r09", "medical"), ("r10", "medical"),
     ("d17", "medical"), ("d02", "medical"), ("d01", "medical"), ("i01", "finance")],
)  # fmt: skip
def test_each_kind_goes_where_it_belongs(doc_id, domain):
    d = decided(doc_id)
    assert (d.outcome, d.decided_by) == (domain, "rule")
    assert d.evidence.scores[domain] >= route.RULE_THRESHOLD


@pytest.mark.parametrize("doc_id", ["r11", "r12", "r13", "r14"])
def test_letters_and_contracts_are_left_to_the_next_step(doc_id):
    d = decided(doc_id)
    assert (d.outcome, d.decided_by) == ("undecided", None)


def test_a_letter_with_a_payment_line_is_not_a_bill():
    pages = DOCS["r11"].pages
    with_line = (
        *pages[:-1],
        fc.with_line(pages[-1], "Total amount paid: Rs. 1,250.00"),
    )
    d = route.decide(RouteInput(with_line))
    assert d.outcome == "undecided"
    assert d.evidence.scores["finance"] < route.RULE_THRESHOLD


def test_a_lab_report_and_a_bill_joined_are_mixed():
    d = route.decide(RouteInput((*DOCS["d01"].pages, *DOCS["i01"].pages)))
    assert (d.outcome, d.decided_by) == ("mixed", "rule")
    assert {p.outcome for p in d.evidence.pages} == {"medical", "finance"}


def test_a_valid_gstin_counts_and_an_invalid_one_does_not():
    good = DOCS["i01"].pages[0].text()
    gstin = next(w for w in good.split() if len(w) == 15 and w[:2].isdigit())
    from domains.finance.routing import routing_rules

    assert "finance.valid_gstin" in routing_rules(f"GSTIN: {gstin}").rules
    broken = gstin[:-1] + ("A" if gstin[-1] != "A" else "B")
    assert "finance.valid_gstin" not in routing_rules(f"GSTIN: {broken}").rules


def test_a_page_is_read_from_its_text_layer_or_its_lines():
    lines = PageText(("Haemoglobin 13.2 g/dL (Ref: 12.0 - 15.0)",) * 3)
    assert route.decide(RouteInput((lines,))).evidence.scores["medical"] > 0
