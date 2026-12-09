"""
The spend view (domains/finance/spend.py): every finance document of the
organisation totalled by month, vendor and tax head by code, checked
against the finance dataset's answer keys, which the expected sums here
are read from directly (the JSON, not the record code). See
docs/finance.md#spend.
"""

import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import insights_service as service
from dataset.invoices import DATASET_DIR
from domains.finance.derive import currency_code
from domains.finance.filing import FILING
from domains.finance.spend import SpendInput, spend
from evals.finance_faultcheck import answer_key, documents
from record.common import ItemStatus, Provenance

TOKEN = "test-internal-token"
FIRST = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
PAIR = ("i12", "i13")  # the dataset's duplicate pair, i13 uploaded later


def key_json(doc_id) -> dict:
    entry = documents()[doc_id]
    return json.loads((DATASET_DIR / entry["key"]).read_text(encoding="utf-8"))


def vendor_of(doc_id) -> str:
    return key_json(doc_id)["vendor"]["printed"]["name"]["text"]


def flagged(record, signal="LC-48"):
    record.document.provenance = Provenance(
        run_id="r",
        node="validate",
        status=ItemStatus.LOW_CONFIDENCE,
        low_confidence_reasons=[f"{signal}: Another invoice has the same vendor."],
    )
    return record


def an_input(doc_id, n, *, status="expected", currency=None) -> SpendInput:
    record = answer_key(doc_id).model_copy(deep=True)
    if doc_id in PAIR:
        flagged(record)
    if currency is not None:
        from domains.finance.record import PrintedText  # noqa: PLC0415

        record.details.printed.currency = PrintedText.model_validate(
            {
                "text": currency,
                "citation": record.details.printed.invoice_number.citation,
            }
        )
    key = FILING.match_key(vendor_of(doc_id))
    return SpendInput(
        document_id=f"doc-{doc_id}",
        name=f"{doc_id}.pdf",
        uploaded_at=FIRST + timedelta(days=n),
        status=documents()[doc_id]["expected_end_state"]
        if status == "expected"
        else status,
        folder_id=f"folder-{key}",
        folder_name=vendor_of(doc_id),
        record=record,
    )


def dataset_inputs() -> list[SpendInput]:
    return [an_input(d, n) for n, d in enumerate(sorted(documents()))]


def expected(group) -> dict[str, Decimal]:
    """The keys' sums, the later of the duplicate pair left out."""
    sums: dict[str, Decimal] = defaultdict(Decimal)
    for doc_id in sorted(documents()):
        if doc_id == "i13":
            continue
        k = key_json(doc_id)
        if k["document"]["type"] == "other":
            continue
        derived = k["totals"]["derived"]
        if group == "month":
            if derived["total"] and k["details"]["derived"]["invoice_date"]:
                sums[k["details"]["derived"]["invoice_date"][:7]] += Decimal(
                    derived["total"]
                )
        elif group == "vendor":
            if derived["total"]:
                key = FILING.match_key(vendor_of(doc_id))
                sums[f"folder-{key}"] += Decimal(derived["total"])
        else:
            taxed = False
            for head in ("cgst", "sgst", "igst", "cess"):
                if derived[head] is not None and k["totals"]["printed"][head]:
                    sums[head] += Decimal(derived[head])
                    taxed = True
            if not taxed and derived["total"]:
                sums["untaxed"] += Decimal(derived["total"])
    return {k: v for k, v in sums.items()}


@pytest.mark.parametrize("group", ["month", "vendor", "tax"])
def test_the_totals_equal_the_answer_keys_sums(group):
    view = spend(dataset_inputs(), group=group)
    got = {r["key"]: Decimal(r["sum"]) for r in view["rows"]}
    assert got == expected(group)
    assert all(r["currency"] == "INR" for r in view["rows"])
    # Every figure lists the documents it adds, each with its cited amount.
    for row in view["rows"]:
        assert sum(Decimal(d["amount"]) for d in row["documents"]) == Decimal(
            row["sum"]
        )
        assert row["count"] == len(row["documents"])
        for d in row["documents"]:
            assert d["page"] >= 1 and d["first_line"] <= d["last_line"]


def test_the_later_of_a_flagged_duplicate_pair_is_left_out_and_listed():
    view = spend(dataset_inputs(), group="vendor")
    assert view["left_out"] == [
        {
            "document_id": "doc-i13",
            "name": "i13.pdf",
            "reason": "duplicate",
            "duplicate_of": "doc-i12",
        }
    ]
    added = {d["document_id"] for r in view["rows"] for d in r["documents"]}
    assert "doc-i12" in added and "doc-i13" not in added
    assert view["counted"] == len(documents()) - 1


def test_a_flagged_invoice_without_an_earlier_copy_is_counted():
    view = spend([an_input("i13", 0)], group="month")
    assert view["left_out"] == [] and view["counted"] == 1


def test_a_document_in_review_is_counted_and_marked():
    view = spend(dataset_inputs(), group="month")
    marked = {
        d["document_id"]
        for r in view["rows"]
        for d in r["documents"]
        if d["needs_review"]
    }
    review = {
        f"doc-{d}"
        for d, e in documents().items()
        if e["expected_end_state"] == "needs_review" and d != "i13"
    }
    assert marked == review
    assert view["needs_review"] == len(review)
    assert sum(r["needs_review"] for r in view["rows"]) == len(review)


def test_currencies_are_never_added_together():
    inputs = [an_input("i01", 0), an_input("i03", 1, currency="USD")]
    inputs.append(an_input("i04", 2, currency="Rs."))
    view = spend(inputs, group="vendor")
    by = {(r["key"], r["currency"]) for r in view["rows"]}
    assert all(c in ("INR", "USD") for _, c in by)
    usd = [r for r in view["rows"] if r["currency"] == "USD"]
    assert [d["document_id"] for r in usd for d in r["documents"]] == ["doc-i03"]
    assert view["currencies"] == ["INR", "USD"]
    assert currency_code(None) == "INR" and currency_code("₹") == "INR"
    assert currency_code("Indian Rupees") == "INR" and currency_code("u s d") == "USD"


def test_failed_and_unfinished_documents_are_never_counted():
    inputs = [
        an_input("i01", 0, status="failed"),
        an_input("i03", 1, status="processing"),
        an_input("i04", 2, status=None),
        an_input("i05", 3),
    ]
    view = spend(inputs, group="month")
    assert view["counted"] == 1
    assert [d["document_id"] for r in view["rows"] for d in r["documents"]] == [
        "doc-i05"
    ]


def test_a_date_range_keeps_the_invoices_dated_within_it():
    view = spend(
        dataset_inputs(), group="month", start=date(2026, 8, 1), end=date(2026, 8, 31)
    )
    assert [r["key"] for r in view["rows"]] == ["2026-08"]
    assert Decimal(view["rows"][0]["sum"]) == expected("month")["2026-08"]
    assert view["from"] == "2026-08-01" and view["to"] == "2026-08-31"


def test_months_come_in_date_order_and_vendors_largest_first():
    months = [r["key"] for r in spend(dataset_inputs(), group="month")["rows"]]
    assert months == sorted(months)
    vendors = spend(dataset_inputs(), group="vendor")["rows"]
    sums = [Decimal(r["sum"]) for r in vendors]
    assert sums == sorted(sums, reverse=True)
    heads = [r["key"] for r in spend(dataset_inputs(), group="tax")["rows"]]
    order = ["cgst", "sgst", "igst", "cess", "untaxed"]
    assert heads == [h for h in order if h in heads]


def test_an_unknown_grouping_is_refused():
    with pytest.raises(ValueError):
        spend([], group="weekday")


# ---------------------------------------------------------------------------
# The organisation view, through the database and the core endpoint
# ---------------------------------------------------------------------------
@pytest.mark.db
def test_the_endpoint_reads_the_organisations_finance_documents_only(db):
    from test_folder_summaries import filed_invoice, vendor_folder

    folder = vendor_folder(db)
    filed_invoice(db, folder, "i02")
    filed_invoice(db, folder, "i06", status="needs_review")
    failed = filed_invoice(db, folder, "i01", status="failed")
    with db.cursor() as cur:
        cur.execute("SELECT org_id FROM folders WHERE id = %s", (folder,))
        (org,) = cur.fetchone()
        # Another organisation's invoice, and a deleted one, are never read.
        cur.execute("INSERT INTO organizations (name) VALUES ('Other') RETURNING id")
        (other,) = cur.fetchone()
        cur.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (failed,))
    service.INTERNAL_API_TOKEN = TOKEN
    client = TestClient(service.app)
    headers = {"X-Internal-Token": TOKEN}
    body = {"domain": "finance", "view": "spend", "org_id": str(org)}
    r = client.post(
        "/internal/org-view",
        json={**body, "params": {"group": "vendor"}},
        headers=headers,
    )
    assert r.status_code == 200, r.text
    view = r.json()
    assert view["counted"] == 2 and view["needs_review"] == 1
    [row] = view["rows"]
    assert row["key"] == folder and row["label"] == "Lotus Print House"
    want = sum(
        Decimal(key_json(d)["totals"]["derived"]["total"]) for d in ("i02", "i06")
    )
    assert Decimal(row["sum"]) == want

    r = client.post(
        "/internal/org-view", json={**body, "org_id": str(other)}, headers=headers
    )
    assert r.status_code == 200 and r.json()["rows"] == []

    for bad in (
        {**body, "view": "nothing"},
        {**body, "domain": "medical"},
        {**body, "params": {"group": "weekday"}},
        {**body, "params": {"from": "not a date"}},
    ):
        assert (
            client.post("/internal/org-view", json=bad, headers=headers).status_code
            == 422
        )
    assert client.post("/internal/org-view", json=body).status_code in (401, 403)
