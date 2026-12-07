"""
The finance pack's eval scoring (evals/finance_score.py) on hand-built
records: the answer keys as they are, then with one thing changed.
"""

from evals import finance_score
from evals.finance_faultcheck import answer_key, documents


def key(doc_id: str = "i01"):
    return answer_key(doc_id).model_copy(deep=True)


def test_the_key_scores_every_value_and_its_type():
    k = key()
    s = finance_score.score_record(k, k)

    assert s.type_correct
    assert s.fields_expected == len(finance_score.values_of(k)) > 0
    assert s.fields_correct == s.fields_expected
    assert s.fields_extra == 0 and s.errors == []
    assert s.lines_got == s.lines_expected == len(k.line_items)


def test_whitespace_is_not_a_misreading():
    k, got = key(), key()
    total = got.totals.printed.total
    got.totals.printed.total = total.model_copy(update={"text": f"  {total.text} "})

    assert finance_score.score_record(got, k).fields_correct == len(
        finance_score.values_of(k)
    )


def test_a_wrong_a_missing_and_an_extra_value_are_told_apart():
    k, got = key(), key()
    got.totals.printed.total = got.totals.printed.total.model_copy(
        update={"text": "999.00"}
    )
    got.vendor.printed.gstin = None
    assert k.details.printed.due_date is not None
    k.details.printed.due_date = None

    s = finance_score.score_record(got, k)

    kinds = {(e.item_id, e.field): e.kind for e in s.errors}
    assert kinds[("totals", "total")] == "wrong"
    assert kinds[("vendor", "gstin")] == "missing"
    assert kinds[("details", "due_date")] == "extra"
    assert s.fields_extra == 1
    assert s.fields_correct == s.fields_expected - 2


def test_no_record_misses_every_value():
    k = key()
    s = finance_score.score_record(None, k)

    assert s.type_got is None and not s.type_correct
    assert s.fields_correct == 0
    assert all(e.kind == "missing" for e in s.errors)


def test_a_wrong_type_is_counted():
    from domains.finance.record import InvoiceType

    k, got = key(), key()
    got.document.type = InvoiceType.RECEIPT

    assert not finance_score.score_record(got, k).type_correct


def test_only_the_later_of_two_twins_is_expected_to_raise_the_duplicate():
    entries = documents()
    first, second = answer_key("i12"), answer_key("i13")
    sharma = [answer_key(d) for d in sorted(entries) if d < "i12"]

    end, signals = finance_score.expected_outcome(entries["i12"], first, sharma)
    assert (end, signals) == ("checks_passed", [])

    end, signals = finance_score.expected_outcome(
        entries["i13"], second, [*sharma, first]
    )
    assert (end, signals) == ("needs_review", ["LC-48"])


def test_other_expectations_are_the_manifests():
    entries = documents()
    for doc_id in ("i01", "i07", "i14"):
        end, signals = finance_score.expected_outcome(
            entries[doc_id], answer_key(doc_id), []
        )
        assert end == entries[doc_id]["expected_end_state"]
        assert signals == sorted(entries[doc_id]["expected_signals"])


def test_the_summary_counts_routing_and_expected_signals():
    k = key()
    good = finance_score.score_record(k, k)
    rows = [
        {"score": good, "end": "checks_passed", "signals": [],
         "expected_end": "checks_passed", "expected_signals": []},
        {"score": good, "end": "needs_review", "signals": ["LC-42"],
         "expected_end": "needs_review", "expected_signals": ["LC-42"]},
        {"score": None, "end": "failed", "signals": [],
         "expected_end": "needs_review", "expected_signals": ["LC-40"]},
        {"score": good, "end": "needs_review", "signals": ["LC-03"],
         "expected_end": "checks_passed", "expected_signals": []},
    ]  # fmt: skip

    s = finance_score.summarise(rows)

    assert s["documents"] == 4
    assert s["classification"] == {"hits": 3, "total": 3, "rate": 1.0}
    assert s["routing"]["hits"] == 2 and s["routing"]["total"] == 4
    assert s["expected_signals_raised"]["hits"] == 1
    assert s["expected_signals_raised"]["total"] == 2
    assert s["clean_flagged"] == 1
