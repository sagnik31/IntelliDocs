"""
An invoice-pack document's type: the model's label checked against
keywords, by the same rule as the medical pack's (see
docs/adr/0002-two-model-steps.md). The keywords name a type only when it
has at least MIN_SIGNALS signals and at least twice as many as the other.
The model's label stands when the keywords agree or have no opinion; the
keywords' type stands when the model gave no usable label or said
`other`; the two naming different parsed types make the document `other`,
for a person.
"""

import re
from dataclasses import dataclass

from domains.invoices.record import InvoiceType

MIN_SIGNALS = 2

_INVOICE = {
    "tax invoice": r"\btax\s+invoice\b",
    "gstin": r"\bGSTIN\b",
    "hsn or sac": r"\b(HSN|SAC)\b",
    "gst split": r"\b(CGST|SGST|IGST|UTGST)\b",
    "place of supply": r"\bplace\s+of\s+supply\b",
    "taxable value": r"\btaxable\s+(value|amount)\b",
    "invoice number": r"\binvoice\s*(no|number|#)\b",
}
_RECEIPT = {
    "receipt": r"\b(receipt|cash\s+memo)\b",
    "received": r"\breceived\s+with\s+thanks\b",
    "payment mode": r"\b(payment\s+mode|paid\s+by|mode\s+of\s+payment)\b",
    "paid": r"\b(amount\s+paid|paid)\b",
    "thank you": r"\bthank\s+you\b",
}
# GST abbreviations are matched as printed: in capitals.
_CASE_SENSITIVE = {"gstin", "hsn or sac", "gst split"}


def _compile(table):
    return {
        name: re.compile(p, 0 if name in _CASE_SENSITIVE else re.IGNORECASE)
        for name, p in table.items()
    }


INVOICE_SIGNALS = _compile(_INVOICE)
RECEIPT_SIGNALS = _compile(_RECEIPT)


@dataclass(frozen=True)
class KeywordCheck:
    invoice_signals: tuple[str, ...]
    receipt_signals: tuple[str, ...]

    @property
    def type(self) -> InvoiceType | None:
        inv, rec = len(self.invoice_signals), len(self.receipt_signals)
        if inv >= MIN_SIGNALS and inv >= 2 * rec:
            return InvoiceType.TAX_INVOICE
        if rec >= MIN_SIGNALS and rec >= 2 * inv:
            return InvoiceType.RECEIPT
        return None

    def step_output(self) -> dict:
        return {
            "invoice_signals": self.invoice_signals,
            "receipt_signals": self.receipt_signals,
        }


def keyword_check(text: str) -> KeywordCheck:
    def found(signals):
        return tuple(name for name, p in signals.items() if p.search(text))

    return KeywordCheck(found(INVOICE_SIGNALS), found(RECEIPT_SIGNALS))


@dataclass(frozen=True)
class Decision:
    type: InvoiceType
    rule: str


def decide(model: InvoiceType | None, keywords: InvoiceType | None) -> Decision:
    if model is None:
        if keywords is None:
            return Decision(InvoiceType.OTHER, "no model label, no keyword type")
        return Decision(keywords, "no model label; keyword type")
    if keywords is None or keywords is model:
        return Decision(model, "model label")
    if model is InvoiceType.OTHER:
        return Decision(keywords, "model said other; keyword type")
    return Decision(InvoiceType.OTHER, "model and keywords disagree")


def disagree(model: InvoiceType | None, keywords: InvoiceType | None) -> bool:
    return model is not None and keywords is not None and model is not keywords
