"""
An invoice parsed in parts: one part per page (an invoice's page holds
far fewer rows than the parse's output cap allows), merged by code. The
vendor's, buyer's and invoice's details come from the first part that
prints each; the totals from the last part that prints each (an invoice
prints its totals at its end); the line items are every part's, in order.
See docs/adr/0002-two-model-steps.md.
"""

from domains.invoices.record import InvoiceParse
from pipeline.parts import ParsePart
from record.pages import PageTranscription


def plan(pages: list[PageTranscription]) -> list[ParsePart]:
    with_lines = [p for p in pages if p.lines] or pages[:1]
    return [
        ParsePart(index=n, page=p.page, first_line=1, last_line=len(p.lines))
        for n, p in enumerate(with_lines)
    ]


def _first(values):
    return next((v for v in values if v is not None), None)


def merge(parses: list[InvoiceParse]) -> InvoiceParse:
    if not parses:
        raise ValueError("there are no parts to merge")
    merged = parses[0].model_copy(deep=True)
    for holder in ("vendor", "buyer", "details"):
        for name in type(getattr(merged, holder)).model_fields:
            value = _first(getattr(getattr(p, holder), name) for p in parses)
            setattr(
                getattr(merged, holder), name, value and value.model_copy(deep=True)
            )
    for name in type(merged.totals).model_fields:
        value = _first(getattr(p.totals, name) for p in reversed(parses))
        setattr(merged.totals, name, value and value.model_copy(deep=True))
    merged.line_items = [i.model_copy(deep=True) for p in parses for i in p.line_items]
    return merged
