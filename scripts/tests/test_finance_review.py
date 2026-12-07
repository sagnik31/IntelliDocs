"""
A person's review of an invoice's record (domains/finance/review.py): a
confirmation or a correction as printed, the reviewed view worked out
again by code, the checks a corrected value goes through, and the AI
service's route dispatching to the record's pack. No database, no model.
"""

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

import domains
from domains.finance import review
from domains.finance.validators import InvoiceCheck
from evals.finance_faultcheck import answer_key
from record.common import ItemStatus, Provenance
from record.review import ReviewError, ReviewRequest

WHEN = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 7)


def provenance(*reasons):
    if reasons:
        return Provenance(
            run_id="r1",
            node="finish",
            status=ItemStatus.LOW_CONFIDENCE,
            low_confidence_reasons=list(reasons),
        )
    return Provenance(run_id="r1", node="finish", status=ItemStatus.VALIDATED)


def marked(record, **reasons):
    """The record with every part validated, except those given reasons."""
    update = {}
    for name, holder in record.holders():
        p = provenance(*reasons.get(name.replace("-", "_"), ()))
        if name.startswith("line-"):
            continue
        update[name] = holder.model_copy(update={"provenance": p})
    lines = [
        i.model_copy(
            update={"provenance": provenance(*reasons.get(i.id.replace("-", "_"), ()))}
        )
        for i in record.line_items
    ]
    return record.model_copy(update={**update, "line_items": lines})


def flagged_invoice(doc="i01"):
    return marked(
        answer_key(doc),
        totals=["LC-42 The subtotal, taxes, cess and round-off don't add up."],
    )


def req(item_id, action="confirm", field=None, value=None, **more):
    return ReviewRequest(
        action=action,
        item_id=item_id,
        field=field,
        value=value,
        reviewer="Asha Rao",
        at=WHEN,
        **more,
    )


def correct(record, item_id, field, value, **more):
    return review.apply_review(
        record, req(item_id, "correct", field, value, **more), today=TODAY
    )


# -------------------------------------------------------------------
# Confirming
# -------------------------------------------------------------------
def test_confirming_a_flagged_part_leaves_nothing_to_review():
    record = flagged_invoice()
    assert review.flagged(record) == 1
    result = review.apply_review(record, req("totals"), today=TODAY)
    p = result.record.totals.provenance
    assert p.status is ItemStatus.CLINICIAN_CONFIRMED
    assert (p.reviewed_by, p.reviewed_at) == ("Asha Rao", WHEN)
    assert p.low_confidence_reasons  # kept: what the review answered
    assert result.signals == ["LC-42"] and result.findings == []
    assert result.flagged == 0


def test_a_confirmation_names_no_field():
    with pytest.raises(ReviewError, match="no field or value"):
        review.apply_review(flagged_invoice(), req("totals", field="total"))


def test_a_duplicate_is_acknowledged_by_name():
    record = marked(answer_key("i01"), document=["LC-48 Another invoice ..."])
    with pytest.raises(ReviewError, match="LC-48 must be acknowledged"):
        review.apply_review(record, req("document"))
    result = review.apply_review(record, req("document", acknowledge=["LC-48"]))
    assert result.flagged == 0
    with pytest.raises(ReviewError, match="LC-13 is not a reason"):
        review.apply_review(record, req("document", acknowledge=["LC-13"]))


# -------------------------------------------------------------------
# Correcting
# -------------------------------------------------------------------
def test_a_correction_sits_beside_the_reading_and_the_view_reads_it_again():
    record = flagged_invoice()
    printed = record.totals.printed.total.text
    result = correct(record, "totals", "total", "Rs. 10,470.00")
    stored = result.record.totals
    assert stored.printed.total.text == printed  # never overwritten
    assert stored.corrections[-1].original == printed
    assert stored.corrections[-1].corrected == "Rs. 10,470.00"
    assert stored.provenance.status is ItemStatus.CLINICIAN_CORRECTED
    view = review.reviewed_view(result.record)
    assert view.totals.printed.total.text == "Rs. 10,470.00"
    assert view.totals.derived.total == Decimal("10470.00")
    assert view.totals.corrections == stored.corrections
    # The total no longer adds up: the reviewer is shown so, never refused.
    assert [f.validator for f in result.findings] == [InvoiceCheck.GRAND_TOTAL]
    assert result.original == printed and result.flagged == 0


def test_a_line_correction_reports_what_it_breaks_elsewhere():
    record = flagged_invoice()
    result = correct(record, "line-1", "amount", "5,400.00")
    found = {(f.validator, f.item_id) for f in result.findings}
    assert (InvoiceCheck.LINE_TOTAL, "line-1") in found
    assert (InvoiceCheck.SUBTOTAL, "totals") in found  # new, on another part
    view = review.reviewed_view(result.record)
    assert view.line_items[0].id == "line-1"
    assert view.line_items[0].derived.amount == Decimal("5400.00")
    # The line is still flagged as it was (it wasn't low confidence).
    assert result.flagged == 1


def test_a_corrected_gstin_gives_its_state_again():
    record = flagged_invoice()
    result = correct(record, "vendor", "gstin", "27AAKCK4821M1Z0")
    view = review.reviewed_view(result.record)
    assert view.vendor.derived.gstin == "27AAKCK4821M1Z0"
    assert view.vendor.derived.state_code == "27"
    assert any(f.validator is InvoiceCheck.GSTIN for f in result.findings)


def test_a_tax_rate_is_corrected_by_its_own_path():
    record = flagged_invoice()
    result = correct(record, "totals", "cgst.rate", "6%")
    assert result.original is None  # no rate was printed with it
    view = review.reviewed_view(result.record)
    assert view.totals.printed.cgst.rate == "6%"
    assert view.totals.derived.cgst_rate == Decimal("6")


def test_what_cant_be_corrected_is_refused_by_field_name():
    record = flagged_invoice()
    with pytest.raises(ReviewError, match="'citation' can't be corrected"):
        correct(record, "line-1", "citation", "x")
    with pytest.raises(ReviewError, match="'document' can't be corrected"):
        correct(record, "document", "type", "receipt")
    with pytest.raises(ReviewError, match="no item 'line-99'"):
        correct(record, "line-99", "amount", "1")
    with pytest.raises(ReviewError, match="unchanged"):
        correct(record, "totals", "total", record.totals.printed.total.text)
    with pytest.raises(ReviewError, match="needs the right value"):
        correct(record, "totals", "total", "  ")


def test_a_sourced_value_not_read_is_never_filled_in():
    record = flagged_invoice()
    buyer = record.buyer.model_copy(
        update={"printed": record.buyer.printed.model_copy(update={"gstin": None})}
    )
    record = record.model_copy(update={"buyer": buyer})
    with pytest.raises(ReviewError, match="nothing was read for 'gstin'"):
        correct(record, "buyer", "gstin", "29AAACB1234F1Z5")
    totals = record.totals.model_copy(
        update={"printed": record.totals.printed.model_copy(update={"cess": None})}
    )
    record = record.model_copy(update={"totals": totals})
    with pytest.raises(ReviewError, match="nothing was read for 'cess'"):
        correct(record, "totals", "cess.rate", "1%")


def undated():
    record = flagged_invoice()
    details = record.details.model_copy(
        update={
            "printed": record.details.printed.model_copy(update={"invoice_date": None}),
            "provenance": provenance("LC-47 The invoice date was not read."),
        }
    )
    return record.model_copy(update={"details": details})


def test_an_undated_invoice_is_dated_from_the_source():
    record = undated()
    result = correct(record, "details", "invoice_date", "14/04/2026")
    assert result.original is None
    assert result.record.details.printed.invoice_date is None
    view = review.reviewed_view(result.record)
    assert view.details.printed.invoice_date is None
    assert view.details.derived.invoice_date == date(2026, 4, 14)
    with pytest.raises(ReviewError, match="in the future"):
        correct(record, "details", "invoice_date", "14/04/2027")
    with pytest.raises(ReviewError, match="not a date that can be read"):
        correct(record, "details", "invoice_date", "April-ish")


def test_a_record_without_corrections_is_its_own_view():
    record = flagged_invoice()
    assert review.reviewed_view(record) is record


# -------------------------------------------------------------------
# Through the pack and the AI service
# -------------------------------------------------------------------
def test_the_pack_returns_the_page_and_the_reviewed_date():
    pack = domains.get(domains.FINANCE)
    data = undated().model_dump(mode="json")
    outcome = pack.apply_review(
        data, req("details", "correct", "invoice_date", "14/04/2026"), today=TODAY
    )
    assert outcome.document_date == "2026-04-14" and outcome.document_date_reviewed
    assert "corrected by Asha Rao" in outcome.html
    assert outcome.flagged == 1  # the totals still await review
    loaded = pack.load_record(outcome.record)
    assert loaded.details.derived.invoice_date == date(2026, 4, 14)


def test_the_service_applies_an_invoice_review(monkeypatch):
    from fastapi.testclient import TestClient

    import insights_service as service

    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", "t" * 32)
    client = TestClient(service.app)
    h = {"X-Internal-Token": "t" * 32}
    data = flagged_invoice().model_dump(mode="json")
    body = {
        "item_id": "totals",
        "action": "correct",
        "field": "total",
        "value": "Rs. 10,470.00",
        "reviewer": "Asha Rao",
        "at": WHEN.isoformat(),
    }
    r = client.post(
        "/internal/review-apply", json={"record": data, "review": body}, headers=h
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["flagged"] == 0 and out["signals"] == ["LC-42"]
    assert [f["validator"] for f in out["findings"]] == ["grand_total"]
    assert out["record"]["totals"]["corrections"][0]["corrected"] == "Rs. 10,470.00"
    assert out["document_date"] == "2026-04-14" and not out["document_date_reviewed"]
    # A refusal names the field, never a value.
    bad = {**body, "field": "citation"}
    r = client.post(
        "/internal/review-apply", json={"record": data, "review": bad}, headers=h
    )
    assert r.status_code == 422 and "citation" in r.json()["detail"]
    r = client.post(
        "/internal/review-apply",
        json={"record": {**data, "domain": "recipes"}, "review": body},
        headers=h,
    )
    assert r.status_code == 422


def test_a_correction_typed_wrong_is_caught_in_the_fault_check():
    from evals import finance_faultcheck as faultcheck

    record = faultcheck.stored_record("i01")
    results = [
        faultcheck.judge_review(f, record) for f in faultcheck.review_faults(record)
    ]
    assert {r.fault for r in results} == {
        "review_total_off",
        "review_tax_amount_off",
        "review_line_amount_off",
        "review_gstin_misread",
    }
    assert all(r.flagged and not r.routed for r in results)
    on_totals = [r for r in results if r.target in ("totals", "vendor")]
    assert all(r.on_target for r in on_totals)
