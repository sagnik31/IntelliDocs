"""
The invoice pack's low-confidence signals: which of the shared signals
(pipeline/signals.py) an invoice's run raises, and the record marked with
them. The rules about the run itself (a page not fully read, a prompt cut
short, an unparsed type, a classifier disagreement, the fallback model)
are the same as every pack's; the findings' signals are the invoice
checks'. See docs/adr/0004-deterministic-checks-decide-routing.md.
"""

from domains.finance.record import InvoiceRecord, InvoiceType, PARSE_MODELS
from domains.finance.validators import InvoiceCheck, InvoiceFinding
from pipeline.recheck import ContextChecks
from pipeline.signals import (
    UNREADABLE,
    Kind,
    SignalHit,
    finding_hits,
    mark,
    page_hits,
    rows,
    run_hits,
)
from record.common import Provenance
from record.findings import Severity


R = Kind.ROUTING
# The finance pack's own signals, in the one table (pipeline/signals.py).
SIGNALS = rows(
    ("LC-40", R, "Quantity times unit price is not the line's amount."),
    ("LC-41", R, "The line amounts don't add up to the subtotal."),
    ("LC-42", R, "The subtotal, taxes, cess and round-off don't add up to the total."),
    ("LC-43", R, "A tax amount is not its rate times the taxable amount."),
    ("LC-44", R, "A GSTIN's format or check character is wrong."),
    (
        "LC-45",
        R,
        "The taxes don't fit the supply: CGST and SGST in equal halves within a"
        " state, IGST between states.",
    ),
    ("LC-46", R, "The due date is before the invoice date."),
    ("LC-47", R, "The invoice number, date, vendor, buyer or total was not read."),
    ("LC-48", R, "Another invoice has the same vendor and number."),
    (
        "LC-49",
        R,
        "A vendor's or buyer's name was read with the transcription's markup,"
        ' or is a label such as "Bill To:".',
    ),
    ("LC-50", R, "A state or place of supply as read names no state."),
    ("LC-51", R, "A tax rate or its taxable base is missing or unusable."),
)

_BY_FINDING = {
    (InvoiceCheck.SOURCE_TEXT, Severity.ERROR): "LC-04",
    (InvoiceCheck.TEXT_LAYER, Severity.FLAG): "LC-03",
    (InvoiceCheck.LINE_TOTAL, Severity.ERROR): "LC-40",
    (InvoiceCheck.SUBTOTAL, Severity.ERROR): "LC-41",
    (InvoiceCheck.GRAND_TOTAL, Severity.ERROR): "LC-42",
    (InvoiceCheck.TAX_AMOUNT, Severity.ERROR): "LC-43",
    (InvoiceCheck.GSTIN, Severity.ERROR): "LC-44",
    (InvoiceCheck.SUPPLY, Severity.FLAG): "LC-45",
    (InvoiceCheck.DATES, Severity.FLAG): "LC-11",
    (InvoiceCheck.DUE_DATE, Severity.FLAG): "LC-46",
    (InvoiceCheck.REQUIRED, Severity.ERROR): "LC-47",
    (InvoiceCheck.DUPLICATE, Severity.FLAG): "LC-48",
    (InvoiceCheck.PARTY_NAME, Severity.ERROR): "LC-49",
    (InvoiceCheck.STATE, Severity.ERROR): "LC-50",
    (InvoiceCheck.TAX_RATE, Severity.FLAG): "LC-51",
    (InvoiceCheck.TAX_RATE, Severity.ERROR): "LC-51",
}
# Hits on the invoice as a whole, whatever part the finding names.
_DOCUMENT_LEVEL = {"LC-45", "LC-47", "LC-48"}


def from_findings(findings: list[InvoiceFinding]) -> list[SignalHit]:
    return finding_hits(
        findings, lambda f: _BY_FINDING.get((f.validator, f.severity)), _DOCUMENT_LEVEL
    )


def unreadable(record: InvoiceRecord) -> list[SignalHit]:
    """LC-01: a value cites a line marked unreadable, or nothing cites one."""
    from domains.finance.validators import cited, printed_values

    hits, seen = [], set()
    for item_id, field, citation, _ in printed_values(record):
        lines = cited(record, citation) or []
        for n in range(citation.first_line, citation.last_line + 1):
            seen.add((citation.page, n))
        if any(UNREADABLE in line for line in lines):
            hits.append(SignalHit(signal="LC-01", item_id=item_id, field=field))
    for page in record.pages:
        for n, line in enumerate(page.lines, start=1):
            if UNREADABLE in line and (page.page, n) not in seen:
                hits.append(
                    SignalHit(signal="LC-01", details={"page": page.page, "line": n})
                )
    return hits


def collect(
    *,
    doc_type: InvoiceType | None,
    record: InvoiceRecord | None,
    parsed: bool,
    findings: list[InvoiceFinding],
    capped_pages=(),
    empty_pages=(),
    truncated_pages=(),
    marker_pages=(),
    parse_truncated: bool = False,
    header_conflicts=(),
    classify_disagree: bool = False,
    record_model_role: str | None = None,
    repairs: int = 0,
    breaker_switches=(),
) -> list[SignalHit]:
    """Every signal for an invoice at the end of its run, in a fixed order."""
    hits: list[SignalHit] = []
    if record is not None:
        hits += unreadable(record)
    hits += page_hits(
        capped_pages=capped_pages,
        empty_pages=empty_pages,
        truncated_pages=truncated_pages,
        parse_truncated=parse_truncated,
        marker_pages=marker_pages,
    )
    hits += from_findings(findings)
    if doc_type in PARSE_MODELS and not parsed:
        hits.append(SignalHit(signal="LC-08"))
    if doc_type is InvoiceType.OTHER:
        hits.append(SignalHit(signal="LC-14"))
    hits += run_hits(
        classify_disagree=classify_disagree,
        text_layer=None if record is None else record.document.has_text_layer,
        parsed=parsed,
        record_model_role=record_model_role,
        repairs=repairs,
        breaker_switches=breaker_switches,
    )
    return hits


def apply(record: InvoiceRecord, hits: list[SignalHit]) -> None:
    """
    Mark each part from the routing hits: low confidence with its reasons,
    or validated. Hits on a part the record lacks go on the document.
    """
    holders: dict[str | None, Provenance] = {}
    for key, holder in record.holders():
        holders[None if key == "document" else key] = holder.provenance
    mark(holders, hits)


def _duplicate_context(record, *, expected=None, peers=None) -> list[InvoiceFinding]:
    """The duplicate check alone, on a type that is parsed (as validate runs it)."""
    from domains.finance.validators import check_duplicates

    if record.document.type is InvoiceType.OTHER:
        return []
    return check_duplicates(record, peers)


# The duplicate check's signal depends on the organisation's other invoices:
# re-checked, with them, when one is corrected, filed or deleted.
CONTEXT = ContextChecks(
    signals=frozenset({"LC-48"}),
    check=_duplicate_context,
    hits=from_findings,
    by_peers=True,
)
