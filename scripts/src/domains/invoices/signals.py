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
from pipeline.signals import UNREADABLE, SignalHit
from record.common import ItemStatus, Provenance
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
    hits = []
    for n, f in enumerate(findings):
        signal = _BY_FINDING.get((f.validator, f.severity))
        if signal is None:
            continue
        item = (
            None if signal in _DOCUMENT_LEVEL or f.item_id == "document" else f.item_id
        )
        hits.append(SignalHit(signal=signal, item_id=item, field=f.field, finding=n))
    return hits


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
    hits += [SignalHit(signal="LC-02", details={"page": p}) for p in capped_pages]
    hits += [
        SignalHit(signal="LC-02", details={"page": p, "reason": "no lines read"})
        for p in empty_pages
    ]
    hits += [SignalHit(signal="LC-18", details={"page": p}) for p in truncated_pages]
    if parse_truncated:
        hits.append(SignalHit(signal="LC-18", details={"step": "parse"}))
    hits += [SignalHit(signal="LC-21", details={"page": p}) for p in marker_pages]
    hits += from_findings(findings)
    if doc_type in PARSE_MODELS and not parsed:
        hits.append(SignalHit(signal="LC-08"))
    if doc_type is InvoiceType.OTHER:
        hits.append(SignalHit(signal="LC-14"))
    if classify_disagree:
        hits.append(SignalHit(signal="LC-15"))
    if record is not None and not record.document.has_text_layer:
        hits.append(SignalHit(signal="LC-I1"))
    if parsed and record_model_role == "fallback":
        hits.append(SignalHit(signal="OP-1"))
    if repairs:
        hits.append(SignalHit(signal="OP-2", details={"repairs": repairs}))
    hits += [SignalHit(signal="OP-3", details=dict(s)) for s in breaker_switches]
    return hits


def apply(record: InvoiceRecord, hits: list[SignalHit]) -> None:
    """
    Mark each part from the routing hits: low confidence with its reasons,
    or validated. Hits on a part the record lacks go on the document.
    """
    holders: dict[str | None, Provenance] = {}
    for key, holder in record.holders():
        holders[None if key == "document" else key] = holder.provenance
    if any(p is None for p in holders.values()):
        raise ValueError("stamp the record's provenance before applying signals")
    reasons: dict[str | None, list[str]] = {}
    for h in hits:
        if not h.routes:
            continue
        key = h.item_id if h.item_id in holders else None
        reasons.setdefault(key, [])
        if h.reason not in reasons[key]:
            reasons[key].append(h.reason)
    for key, provenance in holders.items():
        if key in reasons:
            provenance.low_confidence_reasons = reasons[key]
            provenance.status = ItemStatus.LOW_CONFIDENCE
        else:
            provenance.low_confidence_reasons = []
            provenance.status = ItemStatus.VALIDATED
