"""
The invoice pack's low-confidence signals: which of the shared signals
(pipeline/signals.py) an invoice's run raises, and the record marked with
them. The rules about the run itself (a page not fully read, a prompt cut
short, an unparsed type, a classifier disagreement, the fallback model)
are the same as every pack's; the findings' signals are the invoice
checks'. See docs/adr/0004-deterministic-checks-decide-routing.md.
"""

from domains.invoices.record import InvoiceRecord, InvoiceType, PARSE_MODELS
from domains.invoices.validators import InvoiceCheck, InvoiceFinding
from pipeline.signals import (
    UNREADABLE,
    SignalHit,
    finding_hits,
    mark,
    page_hits,
    run_hits,
)
from record.common import Provenance
from record.findings import Severity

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
}
# Hits on the invoice as a whole, whatever part the finding names.
_DOCUMENT_LEVEL = {"LC-45", "LC-47", "LC-48"}


def from_findings(findings: list[InvoiceFinding]) -> list[SignalHit]:
    return finding_hits(
        findings, lambda f: _BY_FINDING.get((f.validator, f.severity)), _DOCUMENT_LEVEL
    )


def unreadable(record: InvoiceRecord) -> list[SignalHit]:
    """LC-01: a value cites a line marked unreadable, or nothing cites one."""
    from domains.invoices.validators import cited, printed_values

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
