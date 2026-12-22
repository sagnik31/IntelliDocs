"""
The invoice page: one invoice's or receipt's record as HTML, built by code
(docs/adr/0001-extract-and-display.md), and its print layout.

What it shows, and what it never does:
- every value of the record exactly as printed (escaped), each with its
  source: the page and lines it was read from, as "p1:12" or "p1:12-13";
- values code computed from the printed text (dates, the GSTIN's state,
  each amount as a number, the lines' sum and the computed total) next to
  them, each marked "derived";
- for a part that awaits review, the reasons in plain words, from the
  signal table;
- no judgement the record doesn't hold: a computed sum is shown beside the
  printed one, never in its place.

A record with no parsed values (type other, or every parse failed) shows
its page transcriptions instead. The page's own wording is all in TEXT,
so a test can check that every other word on it comes from the record.
"""

import re
from datetime import datetime
from decimal import Decimal

from domains.finance.record import (
    Holder,
    InvoiceRecord,
    InvoiceType,
    Party,
    PrintedAmount,
)
from domains.finance.validators import computed_total, line_sum
from pipeline.signals import SIGNALS
from record.common import REVIEWED, Citation, ItemStatus, PrintedText
from views.html import esc, num, page

TEXT = {
    "tax_invoice": "Tax invoice",
    "receipt": "Receipt",
    "other": "Document of an unsupported type",
    "derived": "derived",
    "awaiting": "Awaiting review",
    "banner": "Some values in this document await review.",
    "banner_document": "About the whole document:",
    "vendor": "Vendor (as printed)",
    "buyer": "Buyer (as printed)",
    "name": "Name",
    "gstin": "GSTIN",
    "address": "Address",
    "state": "State",
    "state_code": "State code",
    "details": "Invoice details",
    "invoice_number": "Number",
    "invoice_date": "Date",
    "due_date": "Due date",
    "place_of_supply": "Place of supply",
    "currency": "Currency",
    "items": "Line items",
    "description": "Description",
    "hsn_sac": "HSN/SAC",
    "quantity": "Quantity",
    "unit_price": "Unit price",
    "tax_rate": "Tax rate",
    "amount": "Amount",
    "computed": "Quantity × unit price",
    "totals": "Totals",
    "printed": "As printed",
    "rate": "Rate",
    "as_number": "As a number",
    "subtotal": "Subtotal",
    "cgst": "CGST",
    "sgst": "SGST",
    "igst": "IGST",
    "cess": "Cess",
    "round_off": "Round-off",
    "total": "Total",
    "line_sum": "Sum of the line amounts",
    "computed_total": "Subtotal + taxes + cess + round-off",
    "transcription": "Transcription",
    "not_parsed": "No values were extracted from this document; "
    "its pages are shown as they were read.",
    "page": "Page",
    "source": "Source",
    "footer": "Values are shown exactly as printed on the document, each "
    "with the page and lines it was read from. Values marked derived "
    "were computed by code from the printed text.",
    "print_printed": "Printed",
    "print_version": "IntelliDocs",
    "print_state": "State",
}

# A document's state in words, the same words as the app's pages.
STATE = {
    "verified": "verified by a person",
    "checks_passed": "passed every check, not read by a person",
    "needs_review": "awaiting review",
    "failed": "could not be read",
    "processing": "still being read",
    "stopped": "processing stopped, not read",
    "not_started": "not read yet",
}

# What a reader calls each field a reason can name.
FIELD_LABELS = {
    "name": "name",
    "gstin": "GSTIN",
    "address": "address",
    "state": "state",
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "due_date": "due date",
    "place_of_supply": "place of supply",
    "currency": "currency",
    "description": "description",
    "hsn_sac": "HSN/SAC",
    "quantity": "quantity",
    "unit_price": "unit price",
    "tax_rate": "tax rate",
    "amount": "amount",
    "subtotal": "subtotal",
    "cgst": "CGST",
    "sgst": "SGST",
    "igst": "IGST",
    "cess": "cess",
    "round_off": "round-off",
    "total": "total",
    "citation": "cited line",
}

_REASON = re.compile(r"^(?P<id>[A-Z]{2}-[A-Z0-9]+)(?: \[(?P<field>.*?)\])?: ")
_TOTALS = ("subtotal", "cgst", "sgst", "igst", "cess", "round_off", "total")


def plain(reason: str) -> tuple[str, str | None]:
    """A stored reason as (the signal's reason text, the field in words)."""
    m = _REASON.match(reason)
    if m is None or m["id"] not in SIGNALS:
        return reason, None
    field = m["field"]
    if field is not None:
        base = field.split(".")[0].split("[")[0]
        field = FIELD_LABELS.get(base, base.replace("_", " "))
    return SIGNALS[m["id"]].reason, field


def _t(key: str) -> str:
    return esc(TEXT[key])


def citation_text(c: Citation) -> str:
    lines = (
        f"{c.first_line}" if c.first_line == c.last_line
        else f"{c.first_line}-{c.last_line}"
    )  # fmt: skip
    return f"p{c.page}:{lines}"


def _src(c: Citation) -> str:
    return f' <cite class="src">{esc(citation_text(c))}</cite>'


def _src_cell(c: Citation) -> str:
    return f'<td class="src">{esc(citation_text(c))}</td>'


def _v(value) -> str:
    return f'<span class="v">{esc(value)}</span>'


def _money(value: Decimal | None) -> str:
    return "" if value is None else f"{value:.2f}"


def _derived(inner: str) -> str:
    return (
        f'<span class="derived">{inner} <span class="tag">{_t("derived")}</span></span>'
    )


def _awaits(holder: Holder | None) -> bool:
    p = holder.provenance if holder is not None else None
    return p is not None and p.status is ItemStatus.LOW_CONFIDENCE


def review_note(holder: Holder) -> str | None:
    """Who confirmed or corrected a part, and what was read; None if no one."""
    p = holder.provenance
    if p is None or p.status not in REVIEWED:
        return None
    if p.status is ItemStatus.CLINICIAN_CORRECTED and holder.corrections:
        last = holder.corrections[-1]
        read = ", ".join(
            f"{c.field}, read as {c.original!r}" if c.original is not None
            else f"{c.field}, read as nothing"
            for c in holder.corrections
        )  # fmt: skip
        return f"corrected by {last.clinician} on {last.at.date().isoformat()} ({read})"
    return f"confirmed by {p.reviewed_by} on {p.reviewed_at.date().isoformat()}"


def _reasons(holder: Holder) -> str:
    if not _awaits(holder):
        note = review_note(holder)
        if note is None:
            return ""
        status = esc(holder.provenance.status.value)
        return f'<p class="reviewed" data-reviewed="{status}">{esc(note)}</p>'
    items = []
    for reason in holder.provenance.low_confidence_reasons:
        text, field = plain(reason)
        about = f"<em>{esc(field)}</em>: " if field else ""
        items.append(f"<li>{about}<span>{esc(text)}</span></li>")
    return (
        f'<div class="reasons-block"><strong>{_t("awaiting")}</strong>'
        f'<ul class="reasons">{"".join(items)}</ul></div>'
    )


def _attrs(key: str, holder: Holder) -> str:
    cls = ' class="review"' if _awaits(holder) else ""
    return f' data-item="{esc(key)}"{cls}'


def _dl_row(label_key: str, value: PrintedText | None, extra: str = "") -> str:
    if value is None:
        return ""
    return (
        f"<dt>{_t(label_key)}</dt><dd>{esc(value.text)}{_src(value.citation)}"
        f"{extra}</dd>"
    )


def _party(key: str, party: Party | None) -> str:
    if party is None:
        return ""
    p = party.printed
    rows = [_dl_row(k, getattr(p, k)) for k in ("name", "gstin", "address", "state")]
    if party.derived.state_code is not None:
        rows.append(
            f"<dt>{_t('state_code')}</dt><dd>{_derived(_v(party.derived.state_code))}</dd>"
        )
    if not any(rows):
        return ""
    return (
        f"<section{_attrs(key, party)}><h2>{_t(key)}</h2><dl>{''.join(rows)}</dl>"
        f"{_reasons(party)}</section>"
    )


def _details(record: InvoiceRecord) -> str:
    d = record.details
    if d is None:
        return ""
    p, dv = d.printed, d.derived

    def dated(value):
        return " " + _derived(_v(value.isoformat())) if value is not None else ""

    rows = [
        _dl_row("invoice_number", p.invoice_number),
        _dl_row("invoice_date", p.invoice_date, dated(dv.invoice_date)),
        _dl_row("due_date", p.due_date, dated(dv.due_date)),
        _dl_row(
            "place_of_supply",
            p.place_of_supply,
            " " + _derived(_v(dv.place_of_supply_code))
            if dv.place_of_supply_code
            else "",
        ),
        _dl_row("currency", p.currency),
    ]
    if not any(rows):
        return ""
    return (
        f"<section{_attrs('details', d)}><h2>{_t('details')}</h2>"
        f"<dl>{''.join(rows)}</dl>{_reasons(d)}</section>"
    )


def _cell(value: str | None) -> str:
    return f"<td>{esc(value)}</td>" if value is not None else "<td></td>"


def _items(record: InvoiceRecord) -> str:
    if not record.line_items:
        return ""
    keys = ("description", "hsn_sac", "quantity", "unit_price", "tax_rate", "amount")
    head = (
        "".join(f"<th>{_t(k)}</th>" for k in keys)
        + f"<th>{_t('computed')}</th><th>{_t('source')}</th>"
    )
    rows = []
    for item in record.line_items:
        p, dv = item.printed, item.derived
        computed = ""
        if dv.quantity is not None and dv.unit_price is not None:
            computed = _derived(_v(_money(dv.quantity * dv.unit_price)))
        cells = "".join(_cell(getattr(p, k)) for k in keys)
        rows.append(
            f"<tr{_attrs(item.id, item)}>{cells}<td>{computed}</td>"
            f"{_src_cell(p.citation)}</tr>"
        )
        reasons = _reasons(item)
        if reasons:
            rows.append(f'<tr class="review"><td colspan="8">{reasons}</td></tr>')
    return (
        f"<section><h2>{_t('items')}</h2><table><thead><tr>{head}</tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></section>"
    )


def _total_row(key: str, printed: PrintedAmount | None, value: Decimal | None) -> str:
    if printed is None:
        return ""
    number = _derived(_v(_money(value))) if value is not None else ""
    return (
        f"<tr><td>{_t(key)}</td><td>{esc(printed.text)}</td>{_cell(printed.rate)}"
        f"<td>{number}</td>{_src_cell(printed.citation)}</tr>"
    )


def _computed_row(key: str, value: Decimal | None) -> str:
    if value is None:
        return ""
    return (
        f"<tr><td>{_t(key)}</td><td></td><td></td>"
        f"<td>{_derived(_v(_money(value)))}</td><td></td></tr>"
    )


def _totals(record: InvoiceRecord) -> str:
    t = record.totals
    if t is None:
        return ""
    rows = [
        _total_row(k, getattr(t.printed, k), getattr(t.derived, k)) for k in _TOTALS
    ]
    rows.append(_computed_row("line_sum", line_sum(record.line_items)))
    rows.append(_computed_row("computed_total", computed_total(record)))
    if not any(rows):
        return ""
    head = "".join(
        f"<th>{_t(k)}</th>"
        for k in ("totals", "printed", "rate", "as_number", "source")
    )
    reasons = _reasons(t)
    return (
        f"<section{_attrs('totals', t)}><h2>{_t('totals')}</h2><table><thead>"
        f"<tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
        f"{reasons}</section>"
    )


def _transcription(record: InvoiceRecord) -> str:
    parts = [f"<section><h2>{_t('transcription')}</h2><p>{_t('not_parsed')}</p>"]
    for p in record.pages:
        lines = "".join(f"<div>{esc(line)}</div>" for line in p.lines)
        parts.append(
            f'<h3>{_t("page")} {_v(num(p.page))}</h3><div class="lines">{lines}</div>'
        )
    parts.append("</section>")
    return "".join(parts)


def _banner(record: InvoiceRecord) -> str:
    if not any(_awaits(h) for _, h in record.holders()):
        return ""
    document = _reasons(record.document)
    if document:
        document = f"<p>{_t('banner_document')}</p>{document}"
    return (
        f'<div class="banner" data-item="review"><p>{_t("banner")}</p>{document}</div>'
    )


def document_body(record: InvoiceRecord, *, parsed: bool = True) -> tuple[str, str]:
    """The invoice page's title and body. Every value carries its source."""
    kind = record.document.type
    title = TEXT[kind.value]
    body = [f"<h1>{esc(title)}</h1>", _banner(record)]
    if parsed and kind is not InvoiceType.OTHER:
        body += [
            _party("vendor", record.vendor),
            _party("buyer", record.buyer),
            _details(record),
            _items(record),
            _totals(record),
        ]
    else:
        body.append(_transcription(record))
    body.append(f"<footer>{_t('footer')}</footer>")
    return title, "\n".join(b for b in body if b)


def document_html(record: InvoiceRecord, *, parsed: bool = True) -> str:
    """The invoice page, a whole HTML document."""
    title, body = document_body(record, parsed=parsed)
    return page(title, body)


def document_print_html(
    record: InvoiceRecord,
    *,
    parsed: bool,
    status: str,
    version: str,
    printed_at: datetime,
) -> str:
    """The invoice page in its print layout: a header, then the same page."""
    title, body = document_body(record, parsed=parsed)
    header = (
        '<div class="print-header" data-section="print-header">'
        f"<p><strong>{_t('print_version')} {esc(version)}</strong> · "
        f"{_t('print_printed')} {esc(printed_at.strftime('%Y-%m-%d %H:%M'))}</p>"
        f"<p>{_t('print_state')}: <strong>{esc(STATE.get(status, status))}</strong></p>"
        "</div>"
    )
    return page(title, header + "\n" + body)
