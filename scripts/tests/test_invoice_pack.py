"""
The invoice pack (domains/finance/): what code derives from printed
text, the checks, the signals, the page, the synthetic dataset and its
fault check, and a whole run of the graph on an invoice with the fake
model client.
"""

import json
from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest

import domains
import llm
from dataset import invoices as invoice_dataset
from domains.finance import classify, derive, signals
from domains.finance.build import build_record
from domains.finance.pack import PACK
from domains.finance.record import InvoiceParse, InvoiceRecord, InvoiceType
from domains.finance.validators import (
    InvoiceCheck,
    InvoicePeer,
    computed_total,
    line_sum,
    peer_of,
    validate,
)
from domains.finance.views import TEXT, citation_text, document_html
from evals import finance_faultcheck as faultcheck
from record.common import ItemStatus, Provenance
from tools import invoke
from tools.base import ToolSource
from tools.record import GET_ITEM, LIST_ITEMS

TODAY = date(2026, 11, 9)
DOCS = faultcheck.documents()


def key(doc_id: str) -> InvoiceRecord:
    return faultcheck.answer_key(doc_id)


def record_of(doc_id: str, parse: InvoiceParse | None = None) -> InvoiceRecord:
    case = faultcheck.clean_case(doc_id)
    return build_record(
        document_id=doc_id,
        doc_type=case.doc_type,
        pages=case.pages,
        has_text_layer=any(p.text_layer for p in case.pages),
        parse=parse or case.parse,
    )


# -------------------------------------------------------------------
# Derived values
# -------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, value",
    [
        ("Rs. 1,18,000.00", Decimal("118000.00")),
        ("₹ 450", Decimal("450")),
        ("INR 1,500.00", Decimal("1500.00")),
        ("12,34,567.5", Decimal("1234567.5")),
        ("-0.40", Decimal("-0.40")),
        ("1,500/-", Decimal("1500")),
        ("1,2,3", None),
        ("twelve", None),
        (None, None),
    ],
)
def test_amounts_are_read_with_indian_digit_grouping(text, value):
    assert derive.parse_amount(text) == value


@pytest.mark.parametrize(
    "text, value",
    [
        ("14/04/2026", date(2026, 4, 14)),
        ("18-06-2026", date(2026, 6, 18)),
        ("02 May 2026", date(2026, 5, 2)),
        ("31/02/2026", None),
        ("2026-04-14", None),
    ],
)
def test_dates_are_read_day_first(text, value):
    assert derive.parse_date(text) == value


def test_a_gstin_check_character_is_the_schemes():
    # A GSTIN widely published as an example of the format, with its check character.
    assert derive.gstin_problem("27AAPFU0939F1ZV") is None
    assert derive.gstin_problem("27AAPFU0939F1ZA") == "a wrong check character"
    assert derive.gstin_problem("99AAPFU0939F1ZV") == "an unknown state code"
    assert derive.gstin_problem("27AAPFU0939F1Z") == "not in the GSTIN format"
    assert derive.normalise_gstin(" 27aapfu 0939f1zv ") == "27AAPFU0939F1ZV"


@pytest.mark.parametrize(
    "text, code",
    [("Karnataka (29)", "29"), ("29-Karnataka", "29"), ("Karnataka", "29"),
     ("Tamil Nadu", "33"), ("Delhi (07)", "07"), ("Mars", None)],
)  # fmt: skip
def test_a_state_is_read_from_its_code_or_name(text, code):
    assert derive.state_code(text) == code


@pytest.mark.parametrize("doc_id", sorted(DOCS))
def test_code_derives_what_the_key_worked_out_on_its_own(doc_id):
    built, expected = record_of(doc_id), key(doc_id)
    for part in ("vendor", "buyer", "details", "totals"):
        assert getattr(built, part).derived == getattr(expected, part).derived, part
    assert [i.derived for i in built.line_items] == [
        i.derived for i in expected.line_items
    ]


# -------------------------------------------------------------------
# Checks and signals
# -------------------------------------------------------------------
@pytest.mark.parametrize("doc_id", sorted(DOCS))
def test_each_clean_document_raises_exactly_its_expected_signals(doc_id):
    outcome = faultcheck.outcome(faultcheck.clean_case(doc_id))
    assert outcome.routing_ids() == sorted(DOCS[doc_id]["expected_signals"])
    assert outcome.end_state == DOCS[doc_id]["expected_end_state"]


def test_the_sums_are_shown_from_the_same_code_the_checks_use():
    record = key("i01")
    assert line_sum(record.line_items) == Decimal("9143.00")
    assert computed_total(record) == record.totals.derived.total


def test_a_duplicate_needs_the_same_vendor_and_number():
    record = record_of("i01")
    me = faultcheck.peer_of(record)
    other_vendor = InvoicePeer(
        document_id="x",
        vendor_gstin="29AAPFU0939F1ZV",
        invoice_number=me.invoice_number,
    )
    same = me.model_copy(update={"document_id": "y"})
    by_name = InvoicePeer(
        document_id="z",
        vendor_name=me.vendor_name.upper(),
        invoice_number=me.invoice_number.lower(),
    )

    def checks(peers):
        return [f.validator for f in validate(record, today=TODAY, peers=peers)]

    assert checks([other_vendor]) == []
    assert checks([same]) == [InvoiceCheck.DUPLICATE]
    # Without a GSTIN on one side, the name decides; case doesn't count.
    assert checks([by_name]) == [InvoiceCheck.DUPLICATE]
    assert checks([me]) == []  # itself


def test_a_missing_round_off_is_never_assumed():
    record = record_of("i04")
    parse = faultcheck.parse_of(key("i04")).model_copy(deep=True)
    parse.totals.round_off = None
    findings = validate(record_of("i04", parse), today=TODAY)
    assert InvoiceCheck.GRAND_TOTAL in {f.validator for f in findings}
    assert record.totals.printed.round_off is not None


def test_a_future_invoice_date_is_flagged():
    findings = validate(record_of("i01"), today=date(2026, 1, 1))
    assert [(f.validator, f.field) for f in findings] == [
        (InvoiceCheck.DATES, "invoice_date")
    ]


# -------------------------------------------------------------------
# Names and states read as printed (the live runs' readings)
# -------------------------------------------------------------------
def _reading(doc_id: str, part: str, field: str, text: str, line_text=None):
    """The key's parse with one value read as `text`, on its own line as the
    transcription wrote it (`line_text`, else the line unchanged)."""
    from record.common import PrintedText

    case = faultcheck.clean_case(doc_id)
    parse = case.parse.model_copy(deep=True)
    old = getattr(getattr(parse, part), field)
    citation = old.citation if old is not None else parse.vendor.address.citation
    pages = case.pages
    if line_text is not None:
        page = pages[citation.page - 1]
        lines = list(page.lines)
        lines[citation.first_line - 1] = line_text
        pages = [*pages]
        pages[citation.page - 1] = page.model_copy(update={"lines": lines})
    setattr(getattr(parse, part), field, PrintedText(text=text, citation=citation))
    record = build_record(document_id=doc_id, doc_type=case.doc_type, pages=pages,
                          has_text_layer=False, parse=parse)  # fmt: skip
    return validate(record, today=TODAY), record


@pytest.mark.parametrize(
    "doc_id, part, text",
    [
        ("i02", "vendor", "# Green Leaf Grocers"),
        ("i06", "vendor", "# Annapurna Caterers"),
    ],
)
def test_a_name_with_the_transcriptions_heading_mark_goes_to_repair(doc_id, part, text):
    findings, _ = _reading(doc_id, part, "name", text, line_text=text)
    found = [f for f in findings if f.validator is InvoiceCheck.PARTY_NAME]
    assert [(f.item_id, f.field, f.severity.value, f.details) for f in found] == [
        (part, "name", "error", {"problem": "markup"})
    ]
    # The source-text check alone passed it: the line prints the "#" too.
    assert InvoiceCheck.SOURCE_TEXT not in {f.validator for f in findings}


def test_a_label_read_as_the_buyers_name_goes_to_repair():
    findings, record = _reading("i03", "buyer", "name", "Bill To:", "Bill To:")
    found = [f for f in findings if f.validator is InvoiceCheck.PARTY_NAME]
    assert [(f.item_id, f.details) for f in found] == [("buyer", {"problem": "label"})]
    hits = signals.from_findings(findings)
    assert ("LC-49", "buyer", "name") in {(h.signal, h.item_id, h.field) for h in hits}


@pytest.mark.parametrize(
    "name",
    ["Sharma Hardware Stores", "Kaveri Office Supplies Pvt. Ltd.", "The Bill Store",
     "Customer Care Ltd", "M/S Lotus Print House", "Tom & Co."],
)  # fmt: skip
def test_a_name_is_left_alone(name):
    from domains.finance.validators import name_problem

    assert name_problem(name) is None


@pytest.mark.parametrize("field", [("vendor", "state"), ("details", "place_of_supply")])
def test_a_city_read_as_a_state_goes_to_repair(field):
    # gemma read "Bengaluru" from i06's address line as the vendor's state
    # and the place of supply; the line prints it, so source text passed.
    part, name = field
    findings, _ = _reading("i06", part, name, "Bengaluru")
    found = [f for f in findings if f.validator is InvoiceCheck.STATE]
    assert [(f.item_id, f.field, f.severity.value) for f in found] == [
        (part, name, "error")
    ]
    assert "LC-50" in {h.signal for h in signals.from_findings(findings)}


@pytest.mark.parametrize(
    "doc_id, taxes", [("i05", ["igst"]), ("i06", ["cgst", "sgst"]), ("i09", ["igst"])]
)
def test_a_rate_its_line_prints_and_the_reading_left_out_goes_to_repair(doc_id, taxes):
    # Both models left these rates out live; the tax check then had a rate
    # only where the lines carried one, and otherwise silently didn't run.
    parse = faultcheck.parse_of(key(doc_id)).model_copy(deep=True)
    for name in taxes:
        amount = getattr(parse.totals, name)
        assert amount.rate and "%" in amount.citation.quote
        setattr(parse.totals, name, amount.model_copy(update={"rate": None}))
    findings = validate(record_of(doc_id, parse), today=TODAY)
    found = [f for f in findings if f.validator is InvoiceCheck.TAX_RATE]
    assert [(f.item_id, f.field, f.severity.value) for f in found] == [
        ("totals", f"{name}.rate", "error") for name in taxes
    ]
    assert "LC-51" in {h.signal for h in signals.from_findings(findings)}


def test_a_tax_whose_line_prints_no_rate_needs_none():
    record = record_of("i01")
    assert record.totals.printed.cgst.rate is None
    assert "%" not in record.totals.printed.cgst.citation.quote
    findings = validate(record, today=TODAY)
    assert InvoiceCheck.TAX_RATE not in {f.validator for f in findings}


@pytest.mark.parametrize("doc_id", sorted(DOCS))
def test_no_clean_key_raises_a_name_state_or_rate_finding(doc_id):
    if key(doc_id).document.type is InvoiceType.OTHER:
        return
    findings = validate(record_of(doc_id), today=TODAY)
    assert not {f.validator for f in findings} & {
        InvoiceCheck.PARTY_NAME,
        InvoiceCheck.STATE,
    }


def test_signals_mark_the_part_the_finding_names():
    record = record_of("i08")
    findings = validate(record, today=TODAY)
    hits = signals.collect(
        doc_type=InvoiceType.TAX_INVOICE, record=record, parsed=True, findings=findings
    )
    for _, holder in record.holders():
        holder.provenance = Provenance(run_id="r", node="validate")
    signals.apply(record, hits)
    marked = {i.id: i.provenance.status for i in record.line_items}
    assert marked["line-2"] is ItemStatus.LOW_CONFIDENCE
    assert marked["line-1"] is ItemStatus.VALIDATED
    assert record.line_items[1].provenance.low_confidence_reasons == [
        "LC-40 [amount]: Quantity times unit price is not the line's amount."
    ]


def test_the_keywords_name_each_documents_type():
    for doc_id, entry in DOCS.items():
        text = "\n".join(line for p in key(doc_id).pages for line in p.lines)
        assert classify.keyword_check(text).type is InvoiceType(entry["type"]), doc_id


# -------------------------------------------------------------------
# The page
# -------------------------------------------------------------------
@pytest.mark.parametrize("doc_id", ["i01", "i04", "i06"])
def test_the_page_shows_every_value_with_its_source(doc_id):
    record = key(doc_id)
    page = document_html(record, parsed=True)
    from views.html import esc

    for item in record.line_items:
        assert esc(item.printed.amount) in page
        assert esc(citation_text(item.printed.citation)) in page
    for part in ("vendor", "buyer", "details", "totals"):
        printed = getattr(record, part).printed
        for name in type(printed).model_fields:
            value = getattr(printed, name)
            if value is not None:
                assert esc(value.text) in page, (part, name)
                assert esc(citation_text(value.citation)) in page, (part, name)
    assert TEXT[record.document.type.value] in page


def test_the_page_escapes_what_the_document_prints():
    record = key("i01").model_copy(deep=True)
    record.line_items[0].printed.description = "<script>x</script>"
    page = document_html(record, parsed=True)
    assert "<script>x" not in page
    assert "&lt;script&gt;x&lt;/script&gt;" in page


def test_an_unparsed_document_shows_its_pages():
    record = key("i01")
    page = document_html(record, parsed=False)
    assert TEXT["not_parsed"] in page
    assert "<table>" not in page


# -------------------------------------------------------------------
# The pack, its schemas and prompts
# -------------------------------------------------------------------
def test_the_pack_is_registered_with_its_prompts():
    assert domains.get("finance") is PACK
    for name, path in PACK.prompt_files.items():
        assert path.read_text(encoding="utf-8").strip(), name
    assert set(PACK.parse_prompts) == set(PACK.parse_models)


def test_the_parse_schema_asks_for_no_derived_value():
    text = json.dumps(PACK.parse_output_schema(InvoiceType.TAX_INVOICE))
    assert "derived" not in text
    for word in ("state_code", "place_of_supply_code", "subtotal_num"):
        assert word not in text


def test_the_identifiers_masked_are_the_parties():
    record = key("i01")
    found = PACK.holder_identifiers(record)
    assert record.vendor.printed.name.text in found
    assert record.vendor.printed.gstin.text in found
    assert record.buyer.printed.name.text in found


def test_a_stored_record_loads_through_its_pack():
    data = key("i03").model_dump(mode="json")
    assert domains.of_record(data) is PACK
    assert domains.load_record(data) == key("i03")


def test_the_record_tools_list_and_read_line_items():
    record = key("i01")
    source = ToolSource(pages=tuple(record.pages), record=record)
    listed = invoke({LIST_ITEMS.name: LIST_ITEMS}, "list_items", {}, source)
    assert [(i.item_id, i.kind) for i in listed.output.items] == [
        (f"line-{n}", "line_item") for n in range(1, 5)
    ]
    item = invoke({GET_ITEM.name: GET_ITEM}, "get_item", {"item_id": "line-2"}, source)
    assert item.output.printed["amount"] == "1,425.00"
    assert item.output.cited_lines == [record.line_items[1].printed.citation.quote]


# -------------------------------------------------------------------
# The dataset and the fault check
# -------------------------------------------------------------------
def test_the_committed_dataset_is_up_to_date():
    expected = invoice_dataset.outputs()
    root = invoice_dataset.DATASET_DIR
    committed = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    assert committed == set(expected), "run `python -m dataset.invoices` in src/"
    for rel, data in expected.items():
        assert (root / rel).read_bytes() == data, rel


def test_every_gstin_in_the_dataset_is_made_up_but_well_formed():
    for doc_id, entry in DOCS.items():
        for part in (key(doc_id).vendor, key(doc_id).buyer):
            if part.derived.gstin and "LC-44" not in entry["expected_signals"]:
                assert derive.gstin_problem(part.derived.gstin) is None


def test_the_fault_check_holds_its_baseline():
    check = faultcheck.run()
    assert faultcheck.gate(check, faultcheck.load_baseline(faultcheck.BASELINE)) == []


# -------------------------------------------------------------------
# The graph, with the fake model
# -------------------------------------------------------------------
@pytest.mark.db
def test_an_invoice_runs_through_the_graph_with_its_pack(db, model_client, monkeypatch):
    from db_rows import add_case, add_case_document
    from pipeline import graph, nodes
    from pipeline.state import initial_state

    monkeypatch.setattr(nodes, "today", lambda: TODAY)
    document_id = add_case_document(db, add_case(db))
    record = key("i01")
    state = initial_state(
        document_id,
        file_path=str(invoice_dataset.DATASET_DIR / DOCS["i01"]["file"]),
        uploaded_by="Dr Test",
        domain="finance",
    )
    model_client.replies[llm.PRIMARY_MODEL] = [
        *("\n".join(p.lines) for p in record.pages),
        json.dumps({"document_type": "tax_invoice"}),
        faultcheck.parse_of(record).model_dump_json(),
    ]

    final = graph.run_document(state)

    assert final["end_state"] == "checks_passed"
    assert isinstance(final["record"], InvoiceRecord)
    assert final["findings"] == []
    assert "<h1>Tax invoice</h1>" in final["insight_html"]
    # The classify and parse prompts were the pack's.
    system = [c["messages"][0]["content"] for c in model_client.calls[-2:]]
    assert system[0] == PACK.prompt_files["classify_invoice"].read_text(
        encoding="utf-8"
    )
    assert system[1] == PACK.prompt_files["parse_invoice"].read_text(encoding="utf-8")
    assert model_client.replies[llm.PRIMARY_MODEL] == []
    # The run records the pack that read the document.
    with db.cursor() as cur:
        cur.execute(
            "SELECT pack, pack_version FROM pipeline_runs WHERE document_id = %s",
            (document_id,),
        )
        assert cur.fetchall() == [("finance", PACK.version)]


# -------------------------------------------------------------------
# A finance document in the job queue
# -------------------------------------------------------------------
@pytest.mark.db
def test_a_finance_document_is_read_with_its_organisations_invoices_as_peers(db):
    import document_jobs as jobs
    from db_rows import add_case, add_case_document

    folder = add_case(db)
    earlier = add_case_document(db, folder)
    other_folder = add_case_document(db, add_case(db))
    gone = add_case_document(db, folder)
    document_id = add_case_document(db, folder)
    with db.cursor() as cur:
        for doc, source in ((earlier, "i02"), (other_folder, "i03"), (gone, "i04")):
            data = key(source).model_dump(mode="json")
            data["document"]["document_id"] = doc
            cur.execute(
                "INSERT INTO document_records (document_id, schema_version, record)"
                " VALUES (%s, %s, %s)",
                (doc, data["schema_version"], json.dumps(data)),
            )
        cur.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (gone,))
        # A person chose the domain, so the run is told it.
        cur.execute(
            "INSERT INTO decisions (document_id, kind, outcome, decided_by)"
            " VALUES (%s, 'route', 'finance', 'user')",
            (document_id,),
        )

    assert jobs.enqueue(db, document_id) == "queued"
    state = jobs.document_state(db, document_id)
    assert state["domain"] == "finance"
    assert state["expected_patient"] is None
    # The organisation's live invoices are compared with it, in upload order.
    assert [p.document_id for p in state["case_peers"]] == [earlier, other_folder]
    assert state["case_peers"][0] == peer_of(key("i02")).model_copy(
        update={"document_id": earlier}
    )


def test_the_medical_pack_compares_no_peers():
    assert domains.get(domains.MEDICAL).case_peers([{}]) is None


# -------------------------------------------------------------------
# The AI service's record routes, for an invoice record
# -------------------------------------------------------------------
def test_the_record_routes_read_an_invoice_with_its_pack(monkeypatch):
    from datetime import datetime, timezone

    from fastapi.testclient import TestClient

    import insights_service as service

    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", "t" * 32)
    client = TestClient(service.app)
    h = {"X-Internal-Token": "t" * 32}
    data = key("i01").model_dump(mode="json")

    r = client.post("/internal/reviewed-view", json={"record": data}, headers=h)
    assert r.status_code == 200 and r.json()["record"] == data

    when = datetime(2026, 12, 5, 9, 0, tzinfo=timezone.utc)
    body = {
        "record": data,
        "status": "checks_passed",
        "version": "dev",
        "printed_at": when.isoformat(),
    }
    r = client.post("/internal/print-view/document", json=body, headers=h)
    assert r.status_code == 200
    html = r.json()["html"]
    assert "<h1>Tax invoice</h1>" in html and 'data-section="print-header"' in html
    bad = {**body, "record": {**data, "domain": "recipes"}}
    r = client.post("/internal/print-view/document", json=bad, headers=h)
    assert r.status_code == 422

    # Invoice values are reviewed through the pack (tests/test_finance_review.py):
    # a part with no provenance has nothing to review, and the route says so
    # naming only the part.
    review = {
        "item_id": "line-1",
        "action": "confirm",
        "reviewer": "x",
        "at": when.isoformat(),
    }
    r = client.post(
        "/internal/review-apply", json={"record": data, "review": review}, headers=h
    )
    assert r.status_code == 422 and "'line-1' has no provenance" in r.json()["detail"]


def test_the_parse_prompt_shows_a_value_s_text_and_citation():
    # Without a worked value both local models left every header value null
    # in a live run; with one, both filled them.
    prompt = PACK.prompt_files["parse_invoice"].read_text(encoding="utf-8")
    example = next(line for line in prompt.splitlines() if '{"text": ' in line)
    value = json.loads(example.strip())
    assert set(value) == {"text", "citation"}
    assert set(value["citation"]) == {"page", "first_line", "last_line", "quote"}
    assert value["citation"]["quote"] == value["text"]
    # The example is invented: no vendor of the datasets.
    vendors = json.dumps([invoice_dataset.manifest()], ensure_ascii=False)
    assert value["text"] not in vendors


@pytest.mark.parametrize(
    "head,rate,amount,expected",
    [
        ("cess", "18%", "10", "LC-43"),
        ("cess", "18%", "18", None),
        ("cess", "18%", "18.01", None),
        ("cess", "18%", "18.02", "LC-43"),
        ("cess", None, "10", "LC-51"),
        ("igst", "18%", "0", "LC-43"),
        ("igst", "18", "10", "LC-51"),
        ("igst", "0%", "0", None),
        ("igst", "18%", "18", None),
        ("igst", "18%", "unreadable", "LC-43"),
    ],
)
def test_tax_on_a_receipt_with_a_balanced_grand_total(head, rate, amount, expected):
    from domains.finance.record import PrintedAmount
    from record.common import Citation

    case = deepcopy(faultcheck.clean_case("i02"))
    case.parse.line_items.clear()
    page = case.pages[0]
    page.text_layer = None

    def printed(label, text, percentage=None):
        line = f"{label} {percentage or ''} {text}"
        page.lines.append(line)
        n = len(page.lines)
        return PrintedAmount(
            text=text,
            rate=percentage,
            citation=Citation(page=1, first_line=n, last_line=n, quote=line),
        )

    t = case.parse.totals
    t.subtotal = printed("Subtotal", "100")
    t.round_off = None
    setattr(t, head, printed(head, amount, rate))
    t.total = printed("Total", str(100 + (derive.parse_amount(amount) or 0)))
    result = faultcheck.outcome(case)
    if expected:
        assert expected in result.routing_ids()
        assert result.end_state == "needs_review"
    else:
        assert not result.routing_ids()
        assert result.end_state == "checks_passed"


def test_percentage_cess_uses_its_own_rate_even_on_gst_rated_lines():
    from domains.finance.validators import expected_tax

    case = deepcopy(faultcheck.clean_case("i11"))
    case.parse.totals.cess = case.parse.totals.igst.model_copy(update={"rate": "1%"})
    record = record_of("i11", case.parse)
    assert expected_tax(record, "cess") == (
        derive.money(record.totals.derived.subtotal / 100),
        1,
    )
