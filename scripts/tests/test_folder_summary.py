"""
A folder's summary (the finance pack's case summary): the facts code
builds with Decimal, each sum cited to every line it used; the overview
check; the page and its print layout; and the core's summary job run for
a case against a throwaway database.
"""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

import domains
import insights_service as service
import llm
from db_rows import add_case, add_case_document
from domains.finance.summary.facts import SummaryInput, build_facts, money
from domains.finance.summary.overview import Overview, check, facts_text
from domains.finance.summary.page import summary_html, summary_print_html
from evals.finance_faultcheck import answer_key, documents
from test_service_logging import line_with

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
