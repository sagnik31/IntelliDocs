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


def _with_total(record, text: str):
    total = record.totals.printed.total
    record.totals.printed.total = total.model_copy(update={"text": text})
    return record


def test_an_amount_is_compared_without_its_currency_mark():
    # Round 1's live cases: the key prints "Rs. 1,572.00" (i02) and
    # "Rs. 1,176.00" (i06); the model read the amount without the mark.
    for doc_id, bare in (("i02", "1,572.00"), ("i06", "1,176.00")):
        k = key(doc_id)
        assert k.totals.printed.total.text == f"Rs. {bare}"
        got = _with_total(key(doc_id), bare)
        assert finance_score.score_record(got, k).errors == []
        # and the other way round: a mark the key doesn't print
        assert (
            finance_score.score_record(k, _with_total(key(doc_id), bare)).errors == []
        )


def test_every_mark_at_either_end_is_taken_off_once():
    k = _with_total(key("i02"), "1,572.00")
    for text in ("Rs.1,572.00", "Rs 1,572.00", "INR 1,572.00", "₹1,572.00",
                 "1,572.00 Rs.", "1,572.00 INR", "rs. 1,572.00"):  # fmt: skip
        got = _with_total(key("i02"), text)
        assert finance_score.score_record(got, k).errors == [], text


def test_an_amounts_digits_still_match_exactly():
    k = key("i02")
    for text in ("Rs. 1,527.00", "1572.00", "1,572.0", "Rs. Rs. 1,572.00"):
        s = finance_score.score_record(_with_total(key("i02"), text), k)
        assert [(e.item_id, e.field, e.kind) for e in s.errors] == [
            ("totals", "total", "wrong")
        ], text


def test_a_line_amount_drops_its_mark_but_not_its_quantity():
    k, got = key("i02"), key("i02")
    line = got.line_items[0]
    line.printed = line.printed.model_copy(
        update={"amount": f"Rs. {line.printed.amount}", "quantity": "Rs. 1"}
    )
    s = finance_score.score_record(got, k)
    assert [(e.item_id, e.field) for e in s.errors] == [(line.id, "quantity")]


def test_a_field_that_is_not_an_amount_keeps_its_rs():
    from domains.finance.record import PrintedText

    k, got = key("i02"), key("i02")
    name = got.vendor.printed.name
    got.vendor.printed.name = PrintedText(
        text=f"Rs {name.text}", citation=name.citation
    )
    s = finance_score.score_record(got, k)
    assert [(e.item_id, e.field, e.kind) for e in s.errors] == [
        ("vendor", "name", "wrong")
    ]


def test_a_currency_extra_or_missing_still_counts():
    # The key convention: the keys hold no currency unless the invoice
    # prints a currency field; a model's "Rs." stays an extra value.
    from domains.finance.record import PrintedText

    k, got = key("i03"), key("i03")
    assert k.details.printed.currency is None
    cite = got.details.printed.invoice_number.citation
    got.details.printed.currency = PrintedText(text="Rs.", citation=cite)
    s = finance_score.score_record(got, k)
    assert s.fields_extra == 1
    assert [(e.field, e.kind) for e in s.errors] == [("currency", "extra")]
    s = finance_score.score_record(k, got)
    assert [(e.field, e.kind) for e in s.errors] == [("currency", "missing")]
