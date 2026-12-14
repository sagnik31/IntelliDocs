"""
The invoice pack's record: what the model reads from an invoice or a
receipt (InvoiceParse, the parse schema) and the stored record built from
it, with the values code derives. See docs/adr/0003-printed-and-derived-values.md
and docs/adr/0018-domain-packs.md.

Every printed value is text exactly as printed, with its citation. The
model is never asked for a number, a date, a state code or a total: the
parse schema has no derived field, and code computes them (derive.py).
"""

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Iterator, Literal

from pydantic import Field, model_validator

from record.common import (
    SCHEMA_VERSION,
    Citation,
    Correction,
    PrintedText,
    Provenance,
    Strict,
    Verbatim,
)
from record.pages import PageTranscription

DOMAIN = "finance"


class InvoiceType(str, Enum):
    TAX_INVOICE = "tax_invoice"
    RECEIPT = "receipt"
    OTHER = "other"


CLASSIFIER_LABELS = tuple(t.value for t in InvoiceType)


class InvoiceClassifierOutput(Strict):
    """The classify step's reply: the document's type, nothing else."""

    document_type: Literal["tax_invoice", "receipt", "other"]


# -------------------------------------------------------------------
# What the model reads (the parse schema)
# -------------------------------------------------------------------
class PrintedParty(Strict):
    """The vendor or the buyer, as printed."""

    name: PrintedText | None = Field(description="The business or person's name.")
    gstin: PrintedText | None = Field(description="The GSTIN exactly as printed.")
    address: PrintedText | None = Field(description="The address as printed.")
    state: PrintedText | None = Field(
        description="The state, or state and code, as printed."
    )


class PrintedInvoiceDetails(Strict):
    """The invoice's own details, as printed."""

    invoice_number: PrintedText | None = Field(
        description="The invoice, bill or receipt number."
    )
    invoice_date: PrintedText | None = Field(description="The invoice's date.")
    due_date: PrintedText | None = Field(description="The due date, if printed.")
    place_of_supply: PrintedText | None = Field(
        description="The place of supply, if printed."
    )
    currency: PrintedText | None = Field(description="The currency, if printed.")


class PrintedLineItem(Strict):
    """One line of the items table, each part copied as printed."""

    citation: Citation
    description: Verbatim = Field(description="What was sold, as printed.")
    hsn_sac: str | None = Field(description="The HSN or SAC code, if printed.")
    quantity: str | None = Field(description="The quantity, as printed.")
    unit_price: str | None = Field(description="The rate per unit, as printed.")
    tax_rate: str | None = Field(description="The line's tax rate, e.g. 18%.")
    amount: Verbatim = Field(description="The line's amount, as printed.")


class PrintedAmount(Strict):
    """One amount of the totals, as printed, with its printed rate if any."""

    citation: Citation
    text: Verbatim = Field(description="The amount exactly as printed.")
    rate: str | None = Field(
        default=None, description="The rate printed with it, e.g. 9%."
    )


class PrintedTotals(Strict):
    subtotal: PrintedAmount | None = Field(
        description="The total before tax (taxable value)."
    )
    cgst: PrintedAmount | None
    sgst: PrintedAmount | None
    igst: PrintedAmount | None
    cess: PrintedAmount | None
    round_off: PrintedAmount | None
    total: PrintedAmount | None = Field(description="The amount payable.")


class InvoiceParse(Strict):
    """What the parse step fills in for a tax invoice or a receipt."""

    vendor: PrintedParty
    buyer: PrintedParty
    details: PrintedInvoiceDetails
    line_items: list[PrintedLineItem]
    totals: PrintedTotals


PARSE_MODELS = {
    InvoiceType.TAX_INVOICE: InvoiceParse,
    InvoiceType.RECEIPT: InvoiceParse,
}


# -------------------------------------------------------------------
# The stored record, with what code derives
# -------------------------------------------------------------------
class Holder(Strict):
    """Anything that carries provenance and review corrections."""

    provenance: Provenance | None = None
    corrections: list[Correction] = []


class PartyDerived(Strict):
    gstin: str | None = None  # without spaces, upper case, when it has 15 chars
    state_code: str | None = None  # from the GSTIN, else the printed state


class Party(Holder):
    printed: PrintedParty
    derived: PartyDerived = PartyDerived()


class DetailsDerived(Strict):
    invoice_date: date | None = None
    due_date: date | None = None
    place_of_supply_code: str | None = None


class Details(Holder):
    printed: PrintedInvoiceDetails
    derived: DetailsDerived = DetailsDerived()


class LineDerived(Strict):
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    tax_rate: Decimal | None = None  # a percentage: 18 for 18%
    amount: Decimal | None = None


class LineItem(Holder):
    id: Verbatim
    printed: PrintedLineItem
    derived: LineDerived = LineDerived()


class TotalsDerived(Strict):
    subtotal: Decimal | None = None
    cgst: Decimal | None = None
    sgst: Decimal | None = None
    igst: Decimal | None = None
    cess: Decimal | None = None
    round_off: Decimal | None = None
    total: Decimal | None = None
    cgst_rate: Decimal | None = None
    sgst_rate: Decimal | None = None
    igst_rate: Decimal | None = None
    cess_rate: Decimal | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


class Totals(Holder):
    printed: PrintedTotals
    derived: TotalsDerived = TotalsDerived()


class InvoiceSource(Holder):
    document_id: str
    type: InvoiceType
    has_text_layer: bool
    uploaded_by: str | None = None


class InvoiceRecord(Strict):
    """One invoice's or receipt's record, stored like every pack's."""

    schema_version: int = SCHEMA_VERSION
    domain: Literal["finance"] = DOMAIN
    document: InvoiceSource
    vendor: Party | None = None
    buyer: Party | None = None
    details: Details | None = None
    totals: Totals | None = None
    line_items: list[LineItem] = []
    pages: list[PageTranscription]

    @model_validator(mode="after")
    def _ids_unique_and_pages_numbered(self):
        ids = [item.id for item in self.line_items]
        if len(ids) != len(set(ids)):
            raise ValueError("item ids must be unique")
        if [p.page for p in self.pages] != list(range(1, len(self.pages) + 1)):
            raise ValueError("pages must be numbered 1..n in order")
        return self

    def items(self) -> Iterator[LineItem]:
        """Every line item, in order."""
        yield from self.line_items

    def holders(self) -> Iterator[tuple[str, Holder]]:
        """Every part that carries provenance, by the id signals use."""
        yield "document", self.document
        for name in ("vendor", "buyer", "details", "totals"):
            part = getattr(self, name)
            if part is not None:
                yield name, part
        for item in self.line_items:
            yield item.id, item
