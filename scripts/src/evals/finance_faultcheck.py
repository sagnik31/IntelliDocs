"""
The invoice pack's fault check: the same measure as evals/faultcheck.py,
on the synthetic invoices (scripts/evals/finance/dataset/). Inject one
known fault at a time into an answer key, run the pack's checks and
signals as the graph's validate and finish nodes do, and count how many
faults reach review. No model.

    python -m evals.faultcheck --pack finance [--out DIR] [--write-baseline]

Most faults are a misreading the whole document agrees with: the value is
changed in the parse, on its cited line and in the PDF's text layer, as
if the document printed it, so only the arithmetic and the rules of the
pack can catch it, never the source-text check. They are: a total, a line
amount, a unit price or a tax amount read wrong; SGST read unequal to
CGST; the GST heads swapped (IGST read on a supply within a state, CGST
and SGST on one between states); a GSTIN's character misread; a due date
read before the invoice date; the vendor's name not read. Three are what
the page's transcription, not the page, put in a value, so they change the
transcription's line and the parse but never the PDF's text layer: a
party's name read with the transcription's Markdown heading mark
(`name_markup`), a party's name read as the label printed before it
(`name_is_label`: "Bill To:" for the buyer, "Sold By:" for the vendor, on a
line of their own), and a state or place of supply read as the city its
address prints (`state_is_city`). One is a part left out: a rate printed
with a tax, not read with it (`tax_rate_unread`). Two are not
the parse's: `duplicate_number` puts another invoice with the same vendor
and number in the folder; `amount_misread` changes an amount in the parse
alone, which the cited line or the text layer contradicts.

The `review_` faults are a reviewer's correction typed wrong: on the clean
record, a total, a tax amount, a line amount or the vendor's GSTIN is
corrected to a value one character off, through the review
(domains/finance/review.py), and the fault is flagged when the checks a
correction goes through find something they did not find on the record
before. A review never routes (the reviewer is shown the findings, and
saves the value only by accepting them), so these are never routed.

Flagged, routed and on target mean what they mean in evals/faultcheck.py,
the clean documents are checked the same way, and the gate is the same:
it fails when a clean document ends anywhere else, when a fault's flagged
rate drops below the committed baseline
(`scripts/evals/finance/faultcheck_baseline.json`), or when a fault has
no baseline.
"""

import argparse
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from functools import cache
from pathlib import Path

import pymupdf

from dataset.invoices import DATASET_DIR
from domains.finance import review, signals
from domains.finance.build import build_record
from domains.finance.derive import state_code
from domains.finance.record import InvoiceParse, InvoiceRecord, InvoiceType
from domains.finance.validators import InvoicePeer, peer_of, validate
from evals.faultcheck import (
    CleanResult,
    FaultCheck,
    Outcome,
    Result,
    _ci,
    baseline_of,
    by_fault,
    gate,
    load_baseline,
    render_markdown,
)
from evals.stats import wilson
from record.common import Citation, ItemStatus, PrintedText, Provenance
from record.pages import PageTranscription
from record.review import ReviewRequest

RESULTS_DIR = DATASET_DIR.parents[1] / "results"
BASELINE = DATASET_DIR.parent / "faultcheck_baseline.json"

# The date check compares with today; fixed so results don't drift.
TODAY = date(2026, 11, 9)


# -------------------------------------------------------------------
# The dataset
# -------------------------------------------------------------------
@cache
def manifest(dataset_dir: Path = DATASET_DIR) -> dict:
    return json.loads((dataset_dir / "manifest.json").read_text(encoding="utf-8"))


def documents(dataset_dir: Path = DATASET_DIR) -> dict[str, dict]:
    return {d["id"]: d for d in manifest(dataset_dir)["documents"]}


@cache
def answer_key(doc_id: str, dataset_dir: Path = DATASET_DIR) -> InvoiceRecord:
    entry = documents(dataset_dir)[doc_id]
    text = (dataset_dir / entry["key"]).read_text(encoding="utf-8")
    return InvoiceRecord.model_validate_json(text)


def parse_of(record: InvoiceRecord) -> InvoiceParse | None:
    """The parse that produces this record: its printed parts."""
    if record.document.type is InvoiceType.OTHER:
        return None
    return InvoiceParse(
        vendor=record.vendor.printed,
        buyer=record.buyer.printed,
        details=record.details.printed,
        line_items=[i.printed for i in record.line_items],
        totals=record.totals.printed,
    )


@cache
def text_layers(doc_id: str, dataset_dir: Path = DATASET_DIR) -> tuple[str, ...] | None:
    entry = documents(dataset_dir)[doc_id]
    if not entry["has_text_layer"]:
        return None
    with pymupdf.open(dataset_dir / entry["file"]) as pdf:
        return tuple(page.get_text() for page in pdf)


def peers_of(doc_id: str, dataset_dir: Path = DATASET_DIR) -> list[InvoicePeer]:
    """The other invoices of the document's folder, as the duplicate check reads them."""
    folder = documents(dataset_dir)[doc_id]["folder"]
    return [
        peer_of(answer_key(other, dataset_dir))
        for other, e in documents(dataset_dir).items()
        if e["folder"] == folder and other != doc_id
    ]


# -------------------------------------------------------------------
# Cases and outcomes
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Case:
    doc_id: str
    doc_type: InvoiceType
    pages: list[PageTranscription]
    parse: InvoiceParse | None
    peers: list[InvoicePeer]


@dataclass(frozen=True)
class Mutant:
    fault: str
    doc_id: str
    target: str | None  # a line id, vendor, details, totals; None for none
    case: Case


def clean_case(doc_id: str, dataset_dir: Path = DATASET_DIR) -> Case:
    key = answer_key(doc_id, dataset_dir)
    layers = text_layers(doc_id, dataset_dir)
    pages = (
        [p.model_copy(update={"text_layer": t}) for p, t in zip(key.pages, layers)]
        if layers is not None
        else list(key.pages)
    )
    return Case(
        doc_id, key.document.type, pages, parse_of(key), peers_of(doc_id, dataset_dir)
    )


def outcome(case: Case) -> Outcome:
    record = build_record(
        document_id=case.doc_id,
        doc_type=case.doc_type,
        pages=case.pages,
        has_text_layer=any(p.text_layer for p in case.pages),
        parse=case.parse,
    )
    findings = (
        validate(record, today=TODAY, peers=case.peers)
        if case.parse is not None
        else []
    )
    hits = signals.collect(
        doc_type=case.doc_type,
        record=record,
        parsed=case.parse is not None,
        findings=findings,
    )
    return Outcome(findings, hits)


# -------------------------------------------------------------------
# Changing a value as the document prints it
# -------------------------------------------------------------------
def _reprinted(
    case: Case, citation: Citation, old: str, new: str
) -> tuple[list, Citation]:
    """
    The pages with `old` read as `new` on the cited line and in the page's
    text layer, and the citation with its quote to match.
    """
    pages = list(case.pages)
    page = pages[citation.page - 1]
    lines = list(page.lines)
    n = citation.first_line - 1
    lines[n] = lines[n].replace(old, new, 1)
    layer = page.text_layer.replace(old, new, 1) if page.text_layer else page.text_layer
    pages[citation.page - 1] = page.model_copy(
        update={"lines": lines, "text_layer": layer}
    )
    quote = "\n".join(lines[citation.first_line - 1 : citation.last_line])
    return pages, citation.model_copy(update={"quote": quote})


def _digit_changed(text: str) -> str | None:
    """The amount with its last whole-rupee digit one higher (9 becomes 8); the
    paise after the decimal point aside, and a "Rs." before the amount."""
    m = list(re.finditer(r"\d", re.sub(r"\.\d+\s*$", "", text)))
    if not m:
        return None
    i = m[-1].start()
    d = text[i]
    return text[:i] + ("8" if d == "9" else str(int(d) + 1)) + text[i + 1 :]


def _with_amount(case: Case, part: str, name: str, new_text: str, fault: str,
                 target: str) -> Mutant:  # fmt: skip
    parse = case.parse.model_copy(deep=True)
    holder = getattr(parse, part)
    old = getattr(holder, name)
    pages, citation = _reprinted(case, old.citation, old.text, new_text)
    setattr(
        holder, name, old.model_copy(update={"text": new_text, "citation": citation})
    )
    return Mutant(fault, case.doc_id, target, replace(case, pages=pages, parse=parse))


def _with_line(case: Case, i: int, field: str, new_text: str, fault: str) -> Mutant:
    parse = case.parse.model_copy(deep=True)
    item = parse.line_items[i]
    pages, citation = _reprinted(case, item.citation, getattr(item, field), new_text)
    parse.line_items[i] = item.model_copy(
        update={field: new_text, "citation": citation}
    )
    return Mutant(
        fault, case.doc_id, f"line-{i + 1}", replace(case, pages=pages, parse=parse)
    )


# -------------------------------------------------------------------
# The faults
# -------------------------------------------------------------------
def _amount_faults(case: Case) -> Iterator[Mutant]:
    t = case.parse.totals
    if t.total is not None and (new := _digit_changed(t.total.text)):
        yield _with_amount(case, "totals", "total", new, "wrong_total", "totals")
    for name in ("cgst", "sgst", "igst"):
        amount = getattr(t, name)
        if amount is not None and (new := _digit_changed(amount.text)):
            yield _with_amount(case, "totals", name, new, "tax_amount_off", "totals")
    for i, item in enumerate(case.parse.line_items):
        if new := _digit_changed(item.amount):
            yield _with_line(case, i, "amount", new, "line_amount_off")
        if item.unit_price and (new := _digit_changed(item.unit_price)):
            yield _with_line(case, i, "unit_price", new, "unit_price_off")
        # Read wrong in the parse alone: the line or the text layer disagrees.
        if new := _digit_changed(item.amount):
            parse = case.parse.model_copy(deep=True)
            parse.line_items[i] = parse.line_items[i].model_copy(update={"amount": new})
            yield Mutant("amount_misread", case.doc_id, f"line-{i + 1}",
                         replace(case, parse=parse))  # fmt: skip


def _supply_faults(case: Case) -> Iterator[Mutant]:
    t = case.parse.totals
    if t.cgst is not None and t.sgst is not None:
        # SGST read one rupee off: the halves no longer match.
        if new := _digit_changed(t.sgst.text):
            yield _with_amount(
                case, "totals", "sgst", new, "cgst_sgst_unequal", "totals"
            )
        # CGST and SGST read as IGST: the heads of a supply within a state.
        parse = case.parse.model_copy(deep=True)
        parse.totals.igst = parse.totals.cgst
        parse.totals.cgst = None
        parse.totals.sgst = None
        yield Mutant(
            "gst_heads_swapped", case.doc_id, "totals", replace(case, parse=parse)
        )
    elif t.igst is not None:
        # IGST read as CGST: the head of a supply within a state.
        parse = case.parse.model_copy(deep=True)
        parse.totals.cgst = parse.totals.igst
        parse.totals.igst = None
        yield Mutant(
            "gst_heads_swapped", case.doc_id, "totals", replace(case, parse=parse)
        )


def _gstin_changed(text: str) -> str:
    """One PAN digit of the GSTIN misread: the format holds, the check fails."""
    i = 7  # the first of the PAN's four digits
    d = text[i]
    return text[:i] + ("8" if d == "9" else str(int(d) + 1)) + text[i + 1 :]


def _document_faults(case: Case) -> Iterator[Mutant]:
    p = case.parse
    if p.vendor.gstin is not None:
        new = _gstin_changed(p.vendor.gstin.text)
        yield _with_amount(case, "vendor", "gstin", new, "gstin_misread", "vendor")
    d = p.details
    if d.due_date is not None and d.invoice_date is not None:
        on = answer_key(case.doc_id).details.derived.invoice_date
        before = (on - timedelta(days=10)).strftime("%d/%m/%Y")
        if re.fullmatch(r"\d{2}/\d{2}/\d{4}", d.due_date.text):
            yield _with_amount(case, "details", "due_date", before, "due_before_date",
                               "details")  # fmt: skip
    if d.invoice_number is not None:
        twin = peer_of(answer_key(case.doc_id)).model_copy(
            update={"document_id": "twin"}
        )
        yield Mutant("duplicate_number", case.doc_id, None,
                     replace(case, peers=[*case.peers, twin]))  # fmt: skip
    if p.vendor.name is not None:
        parse = p.model_copy(deep=True)
        parse.vendor.name = None
        yield Mutant("vendor_unread", case.doc_id, None, replace(case, parse=parse))


def _on_transcription(case: Case, citation: Citation, old: str, new: str):
    """
    The pages with `old` read as `new` on the cited line of the transcription
    alone (the PDF's text layer prints what the page does), and the citation
    with its quote to match.
    """
    pages = list(case.pages)
    page = pages[citation.page - 1]
    lines = list(page.lines)
    n = citation.first_line - 1
    lines[n] = lines[n].replace(old, new, 1)
    pages[citation.page - 1] = page.model_copy(update={"lines": lines})
    quote = "\n".join(lines[citation.first_line - 1 : citation.last_line])
    return pages, citation.model_copy(update={"quote": quote})


def _with_text(case: Case, part: str, name: str, new_text: str, fault: str) -> Mutant:
    """A party's or the details' value read as `new_text` on its own line."""
    parse = case.parse.model_copy(deep=True)
    holder = getattr(parse, part)
    old = getattr(holder, name)
    pages, citation = _on_transcription(case, old.citation, old.text, new_text)
    setattr(
        holder, name, old.model_copy(update={"text": new_text, "citation": citation})
    )
    return Mutant(fault, case.doc_id, part, replace(case, pages=pages, parse=parse))


LABELS = {"vendor": "Sold By:", "buyer": "Bill To:"}


def _name_faults(case: Case) -> Iterator[Mutant]:
    for part in ("vendor", "buyer"):
        name = getattr(case.parse, part).name
        if name is None:
            continue
        yield _with_text(case, part, "name", f"# {name.text}", "name_markup")
        yield _with_text(case, part, "name", LABELS[part], "name_is_label")


def city_of(address: str) -> str | None:
    """The address's last part that names a place but no state ("Jayanagar,
    Bengaluru 560041" gives "Bengaluru"), with its PIN code left off."""
    for chunk in reversed(address.split(",")):
        place = re.sub(r"\b\d{6}\b|\d", "", chunk).strip(" .-")
        if re.fullmatch(r"[A-Za-z][A-Za-z .]+", place) and state_code(place) is None:
            return place
    return None


def _state_faults(case: Case) -> Iterator[Mutant]:
    """A state read as the city its party's address prints, cited there."""
    p = case.parse
    targets = (("vendor", "state", p.vendor), ("buyer", "state", p.buyer),
               ("details", "place_of_supply", p.buyer))  # fmt: skip
    for part, field, party in targets:
        address = party.address
        city = city_of(address.text) if address is not None else None
        if city is None:
            continue
        parse = p.model_copy(deep=True)
        setattr(
            getattr(parse, part), field,
            PrintedText(text=city, citation=address.citation),
        )  # fmt: skip
        yield Mutant("state_is_city", case.doc_id, part, replace(case, parse=parse))


def _rate_faults(case: Case) -> Iterator[Mutant]:
    """A tax read without the rate its line prints."""
    for name in ("cgst", "sgst", "igst", "cess"):
        amount = getattr(case.parse.totals, name)
        if amount is None or not amount.rate:
            continue
        parse = case.parse.model_copy(deep=True)
        setattr(parse.totals, name, amount.model_copy(update={"rate": None}))
        yield Mutant("tax_rate_unread", case.doc_id, "totals",
                     replace(case, parse=parse))  # fmt: skip


def mutants(case: Case) -> Iterator[Mutant]:
    if case.parse is None:
        return
    yield from _amount_faults(case)
    yield from _supply_faults(case)
    yield from _document_faults(case)
    yield from _name_faults(case)
    yield from _state_faults(case)
    yield from _rate_faults(case)


# -------------------------------------------------------------------
# A reviewer's correction typed wrong
# -------------------------------------------------------------------
@dataclass(frozen=True)
class ReviewFault:
    fault: str
    doc_id: str
    target: str  # the part corrected
    field: str
    value: str


def stored_record(doc_id: str, dataset_dir: Path = DATASET_DIR) -> InvoiceRecord:
    """The answer key as a run stores it: every part checked."""
    key = answer_key(doc_id, dataset_dir)
    checked = Provenance(
        run_id="faultcheck", node="finish", status=ItemStatus.VALIDATED
    )
    update: dict = {
        name: holder.model_copy(update={"provenance": checked})
        for name, holder in key.holders()
        if not name.startswith("line-")
    }
    update["line_items"] = [
        i.model_copy(update={"provenance": checked}) for i in key.line_items
    ]
    return key.model_copy(update=update)


def review_faults(record: InvoiceRecord) -> Iterator[ReviewFault]:
    doc = record.document.document_id
    t = record.totals.printed if record.totals is not None else None
    if t is not None and t.total is not None and (new := _digit_changed(t.total.text)):
        yield ReviewFault("review_total_off", doc, "totals", "total", new)
    for name in ("cgst", "sgst", "igst"):
        amount = getattr(t, name, None)
        if amount is not None and (new := _digit_changed(amount.text)):
            yield ReviewFault("review_tax_amount_off", doc, "totals", name, new)
    for item in record.line_items:
        if new := _digit_changed(item.printed.amount):
            yield ReviewFault("review_line_amount_off", doc, item.id, "amount", new)
    vendor = record.vendor
    if vendor is not None and vendor.printed.gstin is not None:
        new = _gstin_changed(vendor.printed.gstin.text)
        yield ReviewFault("review_gstin_misread", doc, "vendor", "gstin", new)


def _finding_key(f) -> tuple:
    return (f.validator, f.item_id, f.field)


def judge_review(fault: ReviewFault, record: InvoiceRecord) -> Result:
    request = ReviewRequest(
        action="correct",
        item_id=fault.target,
        field=fault.field,
        value=fault.value,
        reviewer="Fault check",
        at=datetime.combine(TODAY, time(9), tzinfo=timezone.utc),
    )
    before = {_finding_key(f) for f in review.value_checks(record, TODAY)}
    result = review.apply_review(record, request, today=TODAY)
    new = [f for f in result.findings if _finding_key(f) not in before]
    return Result(
        fault=fault.fault,
        doc_id=fault.doc_id,
        target=fault.target,
        flagged=bool(new),
        routed=False,
        on_target=any(f.item_id == fault.target for f in new),
        signals=[],
        validators=sorted({f.validator.value for f in new}),
    )


# -------------------------------------------------------------------
# Running them
# -------------------------------------------------------------------
_DOCUMENT_PARTS = (None, "document")


def judge(mutant: Mutant, clean: Outcome) -> Result:
    after = outcome(mutant.case)
    before = clean.routing()
    new = [
        h
        for h in after.hits
        if h.routes and (h.signal, h.item_id, h.field) not in before
    ]
    validators = sorted(
        {
            after.findings[h.finding].validator.value
            for h in new
            if h.finding is not None
        }
    )
    if mutant.target is None:
        on_target = any(h.item_id in _DOCUMENT_PARTS for h in new)
    else:
        on_target = any(h.item_id == mutant.target for h in new)
    return Result(
        fault=mutant.fault,
        doc_id=mutant.doc_id,
        target=mutant.target,
        flagged=bool(new),
        routed=after.end_state == "needs_review",
        on_target=on_target,
        signals=sorted({h.signal for h in new}),
        validators=validators,
    )


def run(dataset_dir: Path = DATASET_DIR) -> FaultCheck:
    check = FaultCheck()
    for doc_id, entry in documents(dataset_dir).items():
        case = clean_case(doc_id, dataset_dir)
        clean = outcome(case)
        check.clean.append(
            CleanResult(
                doc_id,
                entry["expected_end_state"],
                clean.end_state,
                entry["expected_signals"],
                clean.routing_ids(),
            )
        )
        for mutant in mutants(case):
            check.results.append(judge(mutant, clean))
        if case.parse is not None:
            record = stored_record(doc_id, dataset_dir)
            for fault in review_faults(record):
                check.results.append(judge_review(fault, record))
    return check


def totals(check: FaultCheck, dataset_dir: Path = DATASET_DIR) -> dict:
    rows = check.results
    split = {d: e["split"] for d, e in documents(dataset_dir).items()}
    return {
        "injected": len(rows),
        "flagged": wilson(sum(r.flagged for r in rows), len(rows)).as_dict(),
        "routed": sum(r.routed for r in rows),
        "on_target": sum(r.on_target for r in rows),
        "by_split": {
            name: wilson(
                sum(r.flagged for r in rows if split[r.doc_id] == name),
                sum(1 for r in rows if split[r.doc_id] == name),
            ).as_dict()
            for name in sorted(set(split.values()))
        },
    }


def build_report(check: FaultCheck, baseline: dict[str, dict]) -> dict:
    return {
        "pack": "finance",
        "today": TODAY.isoformat(),
        "clean": [
            {
                "document": c.doc_id,
                "expected_end_state": c.expected_end_state,
                "end_state": c.end_state,
                "expected_signals": sorted(c.expected_signals),
                "signals": c.signals,
                "right": c.right,
            }
            for c in check.clean
        ],
        "totals": totals(check),
        "faults": by_fault(check),
        "gate": gate(check, baseline),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.faultcheck --pack finance")
    parser.add_argument("--out", type=Path, default=RESULTS_DIR / "faultcheck-finance")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)

    check = run()
    if args.write_baseline:
        BASELINE.write_text(
            json.dumps(baseline_of(check), indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {BASELINE}")
    report = build_report(check, load_baseline(BASELINE))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8"
    )
    (args.out / "report.md").write_text(
        render_markdown(report)
        .replace("# Fault check", "# Fault check: finance", 1)
        .replace("validator 7's today", "the date check's today", 1),
        encoding="utf-8",
    )
    t = report["totals"]
    print(f"invoice faults flagged: {_ci(t['flagged'])}; wrote {args.out}")
    for failure in report["gate"]:
        print(f"FAIL {failure}")
    return 1 if report["gate"] else 0
