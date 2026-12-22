"""
A folder's summary (the finance pack's case summary): the facts code
builds with Decimal, each sum cited to every line it used; the overview
check; the page and its print layout; and the core's summary job run for
a case against a throwaway database.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import domains
import insights_service as service
import llm
from db_rows import add_case, add_case_document
from domains.finance.filing import FILING
from domains.finance.spend import SpendInput, spend
from domains.finance.summary.facts import SummaryInput, build_facts, money
from domains.finance.summary.overview import Overview, check, facts_text
from domains.finance.summary.page import summary_html, summary_print_html
from evals.finance_faultcheck import answer_key, documents
from test_service_logging import line_with
from test_spend import flagged

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
TOKEN = "test-internal-token"


def inputs(folder: str, status: str = "checks_passed") -> list[SummaryInput]:
    return [
        SummaryInput(doc_id, e["file"], NOW, status, answer_key(doc_id))
        for doc_id, e in documents().items()
        if e["folder"] == folder
    ]


def sharma():
    return build_facts(inputs("sharma"))


# -------------------------------------------------------------------
# Facts
# -------------------------------------------------------------------
def test_every_sum_is_worked_out_by_code_and_cites_every_line_it_used():
    facts = sharma()
    totals = [d.total for d in facts.invoices if d.total is not None]
    assert facts.total.total == sum(a.value for a in totals)
    assert all(isinstance(a.value, Decimal) for a in totals)
    assert facts.total.sources == [a.source for a in totals]
    # The groups add up to the whole, and each cites only its own lines.
    for groups in (facts.by_vendor,):
        assert sum(g.total for g in groups) == facts.total.total
        assert sum(g.count for g in groups) == facts.total.count
    for g in facts.by_vendor:
        mine = [d for d in facts.invoices if (d.vendor or "") == g.label]
        assert g.sources == [d.total.source for d in mine if d.total]
    dated = [d.total.value for d in facts.invoices if d.date and d.total]
    assert sum(g.total for g in facts.by_month) == sum(dated)


def test_invoices_are_numbered_in_date_order_and_vendors_largest_first():
    facts = sharma()
    dates = [d.date for d in facts.documents if d.date]
    assert dates == sorted(dates)
    assert [d.number for d in facts.documents] == list(
        range(1, len(facts.documents) + 1)
    )
    assert [g.total for g in facts.by_vendor] == sorted(
        (g.total for g in facts.by_vendor), reverse=True
    )
    assert (facts.first, facts.last) == (dates[0], dates[-1])


def test_tax_heads_add_up_each_tax_as_printed():
    facts = sharma()
    by = {g.label: g for g in facts.by_tax}
    cgst = [d.taxes["cgst"].value for d in facts.invoices if "cgst" in d.taxes]
    assert by["CGST"].total == sum(cgst)
    assert by["CGST"].count == len(cgst)


def test_unfinished_documents_are_counted_not_read_and_flags_counted():
    rows = inputs("home")
    rows[0] = SummaryInput(rows[0].document_id, "x", NOW, "processing", None)
    rows.append(SummaryInput("z", "y", NOW, "failed", None))
    rows[1] = SummaryInput(
        rows[1].document_id, rows[1].name, NOW, "needs_review", rows[1].record
    )
    facts = build_facts(rows)
    assert facts.not_included == 2
    assert len(facts.documents) == 1
    assert facts.awaiting == 1


def test_an_invoice_the_duplicate_check_flagged_is_counted_and_marked():
    rows = inputs("home")
    record = rows[0].record.model_copy(deep=True)
    from record.common import ItemStatus, Provenance

    record.document.provenance = Provenance(
        run_id="r",
        node="validate",
        status=ItemStatus.LOW_CONFIDENCE,
        low_confidence_reasons=["LC-48: same number and vendor as another"],
    )
    rows[0] = SummaryInput(rows[0].document_id, "a", NOW, "needs_review", record)
    facts = build_facts(rows)
    assert facts.duplicates == 1
    html = summary_html(facts, Overview(None, "no_model"), generated_at=NOW)
    assert "possible duplicate" in html


# -------------------------------------------------------------------
# What the total holds that Spend leaves out
# -------------------------------------------------------------------
def copy_of(doc_id, name, day, *, flag=True, **changes) -> SummaryInput:
    """An invoice of the dataset as another document, uploaded on `day`."""
    record = answer_key(doc_id).model_copy(deep=True)
    record.document.document_id = name
    if flag:
        flagged(record)
    if "dated" in changes:
        record.details.derived.invoice_date = changes["dated"]
    if changes.get("no_total"):
        record.totals.derived.total = None
    uploaded = NOW + timedelta(days=day)
    return SummaryInput(name, f"{name}.pdf", uploaded, "needs_review", record)


def repeated(rows) -> list[str]:
    return [a.source.document_id for a in build_facts(rows).repeated.amounts]


def spend_of(rows) -> Decimal:
    view = spend(
        [
            SpendInput(
                r.document_id, r.name, r.uploaded_at, r.status, "f", "F", r.record
            )
            for r in rows
        ],
        group="vendor",
    )
    return sum((Decimal(r["sum"]) for r in view["rows"]), Decimal("0"))


EARLY, LATE = date(2026, 1, 5), date(2026, 3, 5)
PAIRS = {
    # The later upload counts, whichever invoice date comes first.
    "dates-as-uploaded": (
        lambda: [
            copy_of("i12", "a", 0, dated=EARLY),
            copy_of("i12", "b", 1, dated=LATE),
        ],
        ["b"],
    ),
    "dates-the-other-way": (
        lambda: [
            copy_of("i12", "a", 0, dated=LATE),
            copy_of("i12", "b", 1, dated=EARLY),
        ],
        ["b"],
    ),
    "given-in-another-order": (
        lambda: [copy_of("i12", "b", 1), copy_of("i12", "a", 0)],
        ["b"],
    ),
    "only-the-later-flagged": (
        lambda: [copy_of("i12", "a", 0, flag=False), copy_of("i12", "b", 1)],
        ["b"],
    ),
    "only-the-earlier-flagged": (
        lambda: [copy_of("i12", "a", 0), copy_of("i12", "b", 1, flag=False)],
        [],
    ),
    "three-copies": (
        lambda: [copy_of("i12", n, d) for d, n in enumerate("abc")],
        ["b", "c"],
    ),
    "the-later-has-no-total": (
        lambda: [copy_of("i12", "a", 0), copy_of("i12", "b", 1, no_total=True)],
        [],
    ),
    "its-twin-is-elsewhere": (
        lambda: [copy_of("i12", "a", 0), copy_of("i01", "b", 1, flag=False)],
        [],
    ),
}


@pytest.mark.parametrize("case", PAIRS)
def test_the_later_uploads_of_a_pair_are_what_spend_leaves_out(case):
    make, expected = PAIRS[case]
    rows = make()
    facts = build_facts(rows)
    assert repeated(rows) == expected
    assert facts.total.total - facts.repeated.total == spend_of(rows)


def test_the_dataset_s_vendor_with_a_pair_agrees_with_spend():
    vendor = FILING.match_key(answer_key("i13").vendor.printed.name.text)
    rows = []
    for n, doc_id in enumerate(sorted(documents())):
        name = answer_key(doc_id).vendor
        if name and FILING.match_key(name.printed.name.text) == vendor:
            rows.append(copy_of(doc_id, doc_id, n, flag=doc_id in ("i12", "i13")))
    facts = build_facts(rows)
    assert len(rows) > 2 and repeated(rows) == ["i13"]
    assert facts.duplicates == 2  # both are flagged; one is left out
    assert (money(facts.total.total), money(spend_of(rows))) == ("59643.00", "52811.00")
    assert facts.total.total - facts.repeated.total == spend_of(rows)


def repeated_line(rows):
    html = summary_html(build_facts(rows), Overview(None, "no_model"), generated_at=NOW)
    return BeautifulSoup(html, "html.parser").find(attrs={"data-item": "repeated"})


def test_the_page_says_what_spend_leaves_out_and_cites_it():
    line = repeated_line([copy_of("i13", "a", 0), copy_of("i13", "b", 1)])
    cites = [c.extract() for c in line.find_all("cite")]
    assert line.get_text(strip=True) == (
        "Includes 6832.00 from 1 possible duplicate of another invoice here."
        " Spend leaves it out."
    )
    assert [c["data-document-id"] for c in cites] == ["b"]

    line = repeated_line([copy_of("i13", n, d) for d, n in enumerate("abc")])
    cites = [c.extract() for c in line.find_all("cite")]
    assert line.get_text(strip=True).rstrip(" ,") == (
        "Includes 13664.00 from 2 possible duplicates of other invoices here."
        " Spend leaves them out."
    )
    assert [c["data-document-id"] for c in cites] == ["b", "c"]


def test_without_a_pair_the_page_and_the_model_s_facts_are_as_before():
    assert repeated_line(inputs("home")) is None
    # The overview's facts are text a model reads: the pair adds nothing there.
    rows = [copy_of("i13", "a", 0), copy_of("i13", "b", 1)]
    text = facts_text(build_facts(rows)).text
    assert "Spend" not in text and "Possible duplicates flagged: 2." in text


# -------------------------------------------------------------------
# The overview check
# -------------------------------------------------------------------
def test_an_overview_of_the_facts_passes():
    facts = sharma()
    top = facts.by_vendor[0]
    text = (
        f"The folder holds {len(facts.invoices)} invoices dated"
        f" {facts.first.isoformat()} to {facts.last.isoformat()}, totalling"
        f" Rs. {money(facts.total.total)}. {top.label} has the largest total,"
        f" {money(top.total)} across {top.count} invoices."
        f" {facts.awaiting} invoices await review."
    )
    assert check(text, facts_text(facts)).ok


# Overviews the two models wrote in a live run: every number right and beside
# what it is, rejected only for "summary" or "contains".
LIVE_OVERVIEWS = {
    "sharma": [
        "This summary covers 12 invoices dated from 2026-04-14 to 2026-10-02."
        " The total of all invoice totals is 183210.29 across 12 invoices. The"
        " vendors with the largest totals are Deccan Steel Traders with 78028.94"
        " across 2 invoices, Lotus Print House with 59643.00 across 3 invoices,"
        " and Kaveri Office Supplies Pvt. Ltd. with 19926.75 across 3 invoices."
        " There are 8 invoices awaiting review and 0 possible duplicates flagged.",
        "This folder contains 12 invoices dated from 2026-04-14 to 2026-10-02"
        " with a total of 183210.29. The largest totals are from Deccan Steel"
        " Traders at 78028.94 and Lotus Print House at 59643.00. Tax amounts"
        " include 2284.65 for CGST, 2209.50 for SGST, and 21009.78 for IGST."
        " There are 8 invoices awaiting review and 0 possible duplicates flagged.",
    ],
    "home": [
        "This summary covers 2 invoices dated from 2026-05-02 to 2026-07-21. The"
        " total of all invoice totals is 2748.00 across 2 invoices. The vendors"
        " with the largest totals are Green Leaf Grocers with 1572.00 and"
        " Annapurna Caterers with 1176.00. There are 0 invoices flagged for"
        " review and 0 possible duplicates flagged.",
        "This folder contains 2 invoices dated from 2026-05-02 to 2026-07-21 with"
        " a total of 2748.00. The largest totals are from Vendor Green Leaf"
        " Grocers at 1572.00 and Vendor Annapurna Caterers at 1176.00.",
    ],
}


@pytest.mark.parametrize(
    "folder, n", [(f, n) for f, texts in LIVE_OVERVIEWS.items() for n in range(2)]
)
def test_a_live_overview_saying_summary_or_contains_passes(folder, n):
    from evals.finance_overview import folder_facts  # the eval's own facts

    lines = facts_text(folder_facts(folder))
    assert check(LIVE_OVERVIEWS[folder][n], lines).ok


def test_a_wrong_amount_in_a_summary_sentence_still_fails():
    lines = facts_text(sharma())
    text = "This summary covers 12 invoices with a total of 99999.99."
    assert check(text, lines).numbers == ("99999.99",)


def test_digit_grouping_and_trailing_zeros_are_the_same_amount():
    facts = sharma()
    top = facts.by_vendor[0]
    grouped = f"{top.total:,.2f}"
    assert check(f"{top.label} totals ₹{grouped}.", facts_text(facts)).ok


@pytest.mark.parametrize(
    "fault",
    [
        "invented_amount",
        "invented_vendor",
        "swapped_amount",
        "judgement",
        "advice",
        "wrong_largest",
        "wrong_count",
    ],
)
def test_an_overview_saying_what_the_facts_do_not_fails(fault):
    facts = sharma()
    lines = facts_text(facts)
    first, second = facts.by_vendor[0], facts.by_vendor[1]
    text = {
        "invented_amount": f"{first.label} totals 99999.99.",
        "invented_vendor": "Acme Widgets totals 500.00.",
        "swapped_amount": f"{second.label} totals {money(first.total)}.",
        "judgement": f"{first.label} totals {money(first.total)}, which is excessive.",
        "advice": f"You should dispute {first.label}.",
        "wrong_largest": f"{second.label} has the largest total.",
        "wrong_count": f"{first.label} sent {first.count + 7} invoices.",
    }[fault]
    assert not check(text, lines).ok


def test_the_model_reads_the_facts_without_citations():
    text = facts_text(sharma()).text
    assert "Vendors, by total, largest first" in text
    assert " p1:" not in text and "D1" not in text


def test_a_rejected_overview_is_sent_back_once_then_left_out(model_client):
    from domains.finance.summary.overview import write_overview

    model_client.replies[llm.PRIMARY_MODEL] = ["Spending is excessive."] * 2
    out = write_overview(sharma(), "prompt")
    assert (out.outcome, out.attempts) == ("rejected", 2)
    assert "excessive" in model_client.calls[1]["messages"][-1]["content"]


# -------------------------------------------------------------------
# The page and its print layout
# -------------------------------------------------------------------
def test_the_page_cites_every_sum_and_shows_the_overview_escaped():
    facts = sharma()
    html = summary_html(facts, Overview("<b>4</b>", "shown"), generated_at=NOW)
    soup = BeautifulSoup(html, "html.parser")
    for row in soup.select('[data-section="by_vendor"] tbody tr'):
        assert row.select_one("td.src cite")["data-document-id"]
    assert "&lt;b&gt;" in html
    rows = soup.select('[data-section="invoices"] tbody tr')
    assert [r["data-doc"] for r in rows] == [f"D{n}" for n in range(1, len(rows) + 1)]


def test_the_page_names_every_state_a_document_is_left_out_in():
    rows = inputs("home")
    left_out = ("processing", "stopped", "failed")
    rows += [SummaryInput(f"x-{s}", f"{s}.pdf", NOW, s, None) for s in left_out]
    facts = build_facts(rows)
    assert facts.not_included == 3
    html = summary_html(facts, Overview(None, "rejected"), generated_at=NOW)
    text = BeautifulSoup(html, "html.parser").get_text()
    line = text[text.index("Documents not included") :][:90]
    assert all(state in line for state in left_out)


def test_the_print_layout_names_each_document_s_state_now():
    facts = build_facts(inputs("home"))
    html = summary_html(facts, Overview(None, "rejected"), generated_at=NOW)
    first = facts.documents[0].document_id
    printed = summary_print_html(
        html, statuses={first: "verified"}, version="v1", printed_at=NOW
    )
    assert "D1: verified by a person" in printed
    assert "D2: no longer in the app" in printed
    with pytest.raises(ValueError):
        summary_print_html("<p>x</p>", statuses={}, version="v", printed_at=NOW)


def test_the_print_endpoint_picks_the_case_s_pack(monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    client = TestClient(service.app)
    facts = build_facts(inputs("home"))
    html = summary_html(facts, Overview(None, "rejected"), generated_at=NOW)
    body = {"html": html, "statuses": {}, "version": "v", "printed_at": NOW.isoformat()}
    headers = {"X-Internal-Token": TOKEN}
    r = client.post(
        "/internal/print-view/summary", json={**body, "domain": "finance"},
        headers=headers,
    )  # fmt: skip
    assert r.status_code == 200 and "Each amount cites" in r.json()["html"]
    r = client.post(
        "/internal/print-view/summary", json={**body, "domain": "nope"},
        headers=headers,
    )  # fmt: skip
    assert r.status_code == 422


def test_both_packs_offer_a_case_summary():
    for pack in domains.packs().values():
        assert isinstance(pack.summary, domains.base.CaseSummary)
        assert pack.summary.prompt_file.is_file()


# -------------------------------------------------------------------
# The job, for a vendor's folder
# -------------------------------------------------------------------
def add_invoice(db, case_id, doc_id, status="checks_passed") -> str:
    doc = add_case_document(db, case_id, f"/x/{doc_id}")
    record = answer_key(doc_id).model_copy(deep=True)
    record.document.document_id = doc
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO insights (document_id, status) VALUES (%s, %s)", (doc, status)
        )
        cur.execute(
            "INSERT INTO document_records (document_id, schema_version, record)"
            " VALUES (%s, 1, %s)",
            (doc, Jsonb(record.model_dump(mode="json"))),
        )
    return doc


def case_summary(db, case_id):
    with db.cursor() as cur:
        cur.execute(
            "SELECT html, status, error, rerun_requested FROM folder_summaries"
            " WHERE folder_id = %s",
            (case_id,),
        )
        return cur.fetchone() or (None, None, None, None)


def build(case_id):
    claim = service.claim_summary(service.folder_owner("finance"), case_id)
    assert claim is not None
    service.run_summary(service.folder_owner("finance"), case_id, claim)


@pytest.mark.db
def test_a_folder_summary_is_built_from_its_live_invoices(db, model_client, json_log):
    folder = add_case(db)
    other = add_case(db, email="other@hospital.test")
    for doc_id in ("i02", "i06"):
        add_invoice(db, folder, doc_id)
    add_invoice(db, other, "i01")
    facts = build_facts(inputs("home"))
    top = facts.by_vendor[0]
    overview = f"{top.label} has the largest total, {money(top.total)}."
    model_client.replies[llm.PRIMARY_MODEL] = [overview]

    build(folder)

    html, status, error, _ = case_summary(db, folder)
    assert (status, error) == ("completed", None)
    soup = BeautifulSoup(html, "html.parser")
    assert soup.select_one("p.overview").get_text() == overview
    assert len(soup.select('[data-section="invoices"] tbody tr')) == 2
    assert line_with(json_log, "summary_completed")["folder_id"] == folder
    [call] = model_client.calls
    assert call["messages"][1]["content"].startswith("Invoices and receipts: 2.")


@pytest.mark.db
def test_a_folder_with_nothing_read_fails_with_a_reason(db, model_client):
    folder = add_case(db)
    add_case_document(db, folder)
    build(folder)
    html, status, error, _ = case_summary(db, folder)
    assert (html, status) == (None, "failed")
    assert "No processed documents" in error


@pytest.mark.db
def test_deleting_a_document_or_the_folder_clears_its_summary(db, model_client):
    folder = add_case(db)
    doc = add_invoice(db, folder, "i02")
    add_invoice(db, folder, "i06")
    model_client.replies[llm.PRIMARY_MODEL] = ["x"] * 4
    build(folder)
    assert case_summary(db, folder)[0] is not None
    with db.cursor() as cur:
        cur.execute("UPDATE documents SET deleted_at = NOW() WHERE id = %s", (doc,))
    assert case_summary(db, folder)[0] is None
    # The stale refresh builds it again without the deleted invoice.
    assert service.refresh_stale_summary() is True
    html = case_summary(db, folder)[0]
    assert html is not None and "i02" not in html
    with db.cursor() as cur:
        cur.execute("UPDATE folders SET deleted_at = NOW() WHERE id = %s", (folder,))
    assert case_summary(db, folder)[:2] == (None, "completed")
    assert service.claim_summary(service.folder_owner("finance"), folder) is None


@pytest.mark.db
def test_a_case_summary_request_is_queued_behind_a_live_run(db, monkeypatch):
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", TOKEN)
    started = []
    monkeypatch.setattr(service, "run_summary", lambda o, i, c, **kw: started.append(i))
    folder = add_case(db)
    client = TestClient(service.app)
    headers = {"X-Internal-Token": TOKEN}
    first = client.post(
        "/internal/generate-summary",
        json={"domain": "finance", "owner_id": folder},
        headers=headers,
    )
    second = client.post(
        "/internal/generate-summary",
        json={"domain": "finance", "owner_id": folder},
        headers=headers,
    )
    assert first.json() == {"status": "accepted"}
    assert second.json() == {"status": "queued"}
    assert started == [folder]
    assert case_summary(db, folder)[3] is True


@pytest.mark.db
def test_a_case_summary_failure_is_masked_with_the_printed_parties(db):
    folder = add_case(db)
    add_invoice(db, folder, "i02")
    vendor = answer_key("i02").vendor.printed.name.text
    with db.cursor() as cur:
        known = service.folder_owner("finance").identifiers(cur, folder)
    assert vendor in known


def test_currency_partitions_totals_and_repeats():
    rows = [copy_of("i12", str(i), i) for i in range(3)]
    for row in rows[1:]:
        p = row.record.details.printed
        p.currency = p.invoice_number.model_copy(update={"text": "USD"})
    facts = build_facts(rows)
    assert repeated(rows) == ["2"]
    for groups in (facts.totals, facts.by_vendor, facts.by_month, facts.by_tax):
        assert {g.currency for g in groups} == {"INR", "USD"}
        for g in groups:
            assert {s.document_id for s in g.sources} == (
                {"0"} if g.currency == "INR" else {"1", "2"}
            )
    lines = facts_text(facts)
    html = summary_html(facts, Overview(None, "no_model"), generated_at=NOW)
    for g in facts.totals:
        label = f"{g.currency} {money(g.total)}"
        assert label in lines.text and label in html
        assert check(f"The invoices total {label}.", lines).ok
    single = build_facts(rows[1:])
    assert "USD " in facts_text(single).text
    assert "USD " in summary_html(single, Overview(None, "no_model"), generated_at=NOW)
    assert not check(
        f"The invoices total USD {money(facts.totals[0].total)}.", lines
    ).ok
    assert not check(
        f"The invoices total {money(sum(g.total for g in facts.totals))}.", lines
    ).ok
    assert (
        len(
            spend(
                [
                    SpendInput(
                        r.document_id,
                        r.name,
                        r.uploaded_at,
                        r.status,
                        "f",
                        "F",
                        r.record,
                    )
                    for r in rows
                ],
                group="vendor",
            )["rows"]
        )
        == 2
    )
