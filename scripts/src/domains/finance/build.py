"""
The record of one invoice or receipt, built by code from its parse: the
printed values as the model read them and the values derive.py computes
from them. See docs/adr/0003-printed-and-derived-values.md.
"""

from domains.finance.derive import (
    normalise_gstin,
    parse_amount,
    parse_date,
    parse_rate,
    state_code,
)
from domains.finance.record import (
    Details,
    DetailsDerived,
    InvoiceParse,
    InvoiceRecord,
    InvoiceSource,
    InvoiceType,
    LineDerived,
    LineItem,
    Party,
    PartyDerived,
    PrintedParty,
    Totals,
    TotalsDerived,
)
from record.pages import PageTranscription


def _text(printed) -> str | None:
    return printed.text if printed is not None else None


def party(printed: PrintedParty) -> Party:
    gstin = normalise_gstin(_text(printed.gstin))
    code = gstin[:2] if gstin and gstin[:2].isdigit() else None
    return Party(
        printed=printed,
        derived=PartyDerived(
            gstin=gstin, state_code=code or state_code(_text(printed.state))
        ),
    )


def details(printed, added_date: str | None = None) -> Details:
    """The invoice's details; `added_date` is a date a reviewer entered where
    none was printed (domains/finance/review.py)."""
    date_text = _text(printed.invoice_date) or added_date
    return Details(
        printed=printed,
        derived=DetailsDerived(
            invoice_date=parse_date(date_text),
            due_date=parse_date(_text(printed.due_date)),
            place_of_supply_code=state_code(_text(printed.place_of_supply)),
        ),
    )


def line_item(n: int, printed) -> LineItem:
    return LineItem(
        id=f"line-{n}",
        printed=printed,
        derived=LineDerived(
            quantity=parse_amount(printed.quantity),
            unit_price=parse_amount(printed.unit_price),
            tax_rate=parse_rate(printed.tax_rate),
            amount=parse_amount(printed.amount),
        ),
    )


def totals(printed) -> Totals:
    amounts = {
        name: parse_amount(_text(getattr(printed, name)))
        for name in ("subtotal", "cgst", "sgst", "igst", "cess", "round_off", "total")
    }
    rates = {
        f"{name}_rate": parse_rate(getattr(printed, name).rate)
        if getattr(printed, name) is not None
        else None
        for name in ("cgst", "sgst", "igst", "cess")
    }
    return Totals(printed=printed, derived=TotalsDerived(**amounts, **rates))


def build_record(
    *,
    document_id: str,
    doc_type: InvoiceType,
    pages: list[PageTranscription],
    has_text_layer: bool,
    parse: InvoiceParse | None,
    uploaded_by: str | None = None,
) -> InvoiceRecord:
    """
    The record of one document. `parse` is None for a type that isn't
    parsed (other), or a parsed type whose every parse failed: the record
    then holds the pages alone.
    """
    source = InvoiceSource(
        document_id=document_id,
        type=doc_type,
        has_text_layer=has_text_layer,
        uploaded_by=uploaded_by,
    )
    if parse is None:
        return InvoiceRecord(document=source, pages=pages)
    return InvoiceRecord(
        document=source,
        vendor=party(parse.vendor),
        buyer=party(parse.buyer),
        details=details(parse.details),
        totals=totals(parse.totals),
        line_items=[line_item(n, p) for n, p in enumerate(parse.line_items, start=1)],
        pages=pages,
    )
