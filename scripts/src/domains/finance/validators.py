"""
The invoice pack's checks: deterministic code, never a model. Each
returns findings for the pipeline to route on, as the medical checks do:
an error means the parse may be wrong and goes to repair, a flag means
the document itself is in doubt and goes to a person. See
docs/adr/0004-deterministic-checks-decide-routing.md and
docs/adr/0018-domain-packs.md.

Amounts are compared to the paisa: a computed amount is rounded half up
to two places, and differs from a printed one when they are more than
TOLERANCE apart. A tax computed line by line may round once per line, so
its tolerance is TOLERANCE per line. A total that rounds to the rupee must
print its round-off: a missing round-off is a mismatch, never assumed.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal
from enum import Enum

from domains.finance.derive import gstin_problem, money, state_code
from domains.finance.record import InvoiceRecord, InvoiceType, LineItem
from record.common import Citation, Strict
from record.findings import Severity

TOLERANCE = Decimal("0.01")


class InvoiceCheck(str, Enum):
    SOURCE_TEXT = "source_text"  # each value is on its cited lines
    TEXT_LAYER = "text_layer"  # each amount is in the PDF's own text
    LINE_TOTAL = "line_total"  # quantity x unit price = the line's amount
    SUBTOTAL = "subtotal"  # the lines add up to the subtotal
    GRAND_TOTAL = "grand_total"  # subtotal + taxes + cess + round-off = total
    TAX_AMOUNT = "tax_amount"  # each tax is its rate x its taxable amount
    TAX_RATE = "tax_rate"  # a rate printed with a tax is read with it
    GSTIN = "gstin"  # format and check character
    SUPPLY = "supply"  # CGST+SGST within a state, IGST between states
    DATES = "dates"  # dates readable and not in the future
    DUE_DATE = "due_date"  # the due date is not before the invoice date
    REQUIRED = "required"  # number, date, vendor, buyer and total present
    DUPLICATE = "duplicate"  # no other invoice of the vendor with this number
    PARTY_NAME = "party_name"  # a name, not the page's markup or a label
    STATE = "state"  # a printed state or place of supply names a state


class InvoiceFinding(Strict):
    validator: InvoiceCheck
    severity: Severity
    message: str
    item_id: str | None = None  # a line id, vendor, buyer, details, totals, document
    field: str | None = None
    page: int | None = None
    lines: list[int] = []
    details: dict[str, str] = {}


class InvoicePeer(Strict):
    """Another invoice of the same case, for the duplicate check."""

    document_id: str
    vendor_gstin: str | None = None
    vendor_name: str | None = None
    invoice_number: str | None = None


def _finding(check, severity, message, item_id=None, field=None, citation=None, **d):
    return InvoiceFinding(
        validator=check,
        severity=severity,
        message=message,
        item_id=item_id,
        field=field,
        page=citation.page if citation else None,
        lines=list(range(citation.first_line, citation.last_line + 1))
        if citation
        else [],
        details={k: str(v) for k, v in d.items()},
    )


# -------------------------------------------------------------------
# 1. Source text: each value on its cited lines, as whole tokens
# -------------------------------------------------------------------
def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def on_lines(value: str, lines: list[str]) -> bool:
    """Whether `value` is printed, as whole tokens, in `lines`."""
    v = _norm(value)
    if not v:
        return False
    text = _norm(" ".join(lines))
    pattern = (
        r"(?<![0-9A-Za-z])(?<![0-9][.,])"
        + re.escape(v)
        + r"(?![0-9A-Za-z])(?![.,][0-9])"
    )
    return re.search(pattern, text) is not None


def cited(record: InvoiceRecord, citation: Citation) -> list[str] | None:
    """The lines a citation points at, or None when they don't exist."""
    if not 1 <= citation.page <= len(record.pages):
        return None
    page = record.pages[citation.page - 1]
    if citation.last_line > len(page.lines):
        return None
    return page.lines[citation.first_line - 1 : citation.last_line]


def printed_values(record: InvoiceRecord):
    """(item id, field, citation, text) for every printed value."""
    for name in ("vendor", "buyer", "details"):
        part = getattr(record, name)
        if part is None:
            continue
        for field in type(part.printed).model_fields:
            p = getattr(part.printed, field)
            if p is not None:
                yield name, field, p.citation, p.text
    if record.totals is not None:
        for field in type(record.totals.printed).model_fields:
            p = getattr(record.totals.printed, field)
            if p is None:
                continue
            yield "totals", field, p.citation, p.text
            if p.rate:
                yield "totals", f"{field}.rate", p.citation, p.rate
    for item in record.line_items:
        printed = item.printed
        for field in (
            "description",
            "hsn_sac",
            "quantity",
            "unit_price",
            "tax_rate",
            "amount",
        ):
            text = getattr(printed, field)
            if text is not None:
                yield item.id, field, printed.citation, text


def check_source_text(record: InvoiceRecord) -> list[InvoiceFinding]:
    found = []
    for item_id, field, citation, text in printed_values(record):
        lines = cited(record, citation)
        if lines is None:
            found.append(_finding(
                InvoiceCheck.SOURCE_TEXT, Severity.ERROR,
                "The citation points at lines the page doesn't have.",
                item_id, field, citation,
            ))  # fmt: skip
        elif not on_lines(text, lines):
            found.append(_finding(
                InvoiceCheck.SOURCE_TEXT, Severity.ERROR,
                f"The {field} is not on the lines it cites.",
                item_id, field, citation,
            ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 2. Text layer: each amount is in the PDF's own text of its page
# -------------------------------------------------------------------
_AMOUNT_FIELDS = {"quantity", "unit_price", "amount"}


def check_text_layer(record: InvoiceRecord) -> list[InvoiceFinding]:
    if not record.document.has_text_layer:
        return []
    found = []
    for item_id, field, citation, text in printed_values(record):
        numeric = item_id == "totals" and "." not in field
        if not (numeric or field in _AMOUNT_FIELDS):
            continue
        if not 1 <= citation.page <= len(record.pages):
            continue
        layer = record.pages[citation.page - 1].text_layer
        if layer is None:
            continue
        if not on_lines(text, [layer]):
            found.append(_finding(
                InvoiceCheck.TEXT_LAYER, Severity.FLAG,
                f"The {field} differs from the PDF's own text.",
                item_id, field, citation,
            ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 3-6. Arithmetic
# -------------------------------------------------------------------
def _off(a: Decimal, b: Decimal, tolerance: Decimal = TOLERANCE) -> bool:
    return abs(money(a) - money(b)) > tolerance


def check_line_totals(record: InvoiceRecord) -> list[InvoiceFinding]:
    found = []
    for item in record.line_items:
        d = item.derived
        if None in (d.quantity, d.unit_price, d.amount):
            continue
        if _off(d.quantity * d.unit_price, d.amount):
            found.append(_finding(
                InvoiceCheck.LINE_TOTAL, Severity.ERROR,
                "Quantity times unit price is not the line's amount.",
                item.id, "amount", item.printed.citation,
                computed=money(d.quantity * d.unit_price),
            ))  # fmt: skip
    return found


def line_sum(lines: list[LineItem]) -> Decimal | None:
    """The lines' amounts added up; None when a line's amount isn't readable."""
    amounts = [item.derived.amount for item in lines]
    if not amounts or any(a is None for a in amounts):
        return None
    return sum(amounts, Decimal(0))


def check_subtotal(record: InvoiceRecord) -> list[InvoiceFinding]:
    t = record.totals
    if t is None or t.derived.subtotal is None:
        return []
    lines = line_sum(record.line_items)
    if lines is None or not _off(lines, t.derived.subtotal):
        return []
    return [_finding(
        InvoiceCheck.SUBTOTAL, Severity.ERROR,
        "The line amounts don't add up to the subtotal.",
        "totals", "subtotal", t.printed.subtotal.citation, computed=money(lines),
    )]  # fmt: skip


_ADDED = ("cgst", "sgst", "igst", "cess", "round_off")


def computed_total(record: InvoiceRecord) -> Decimal | None:
    """
    The subtotal (else the lines' sum) plus the taxes, cess and round-off;
    None when a part it needs is printed but can't be read.
    """
    t = record.totals
    if t is None:
        return None
    d = t.derived
    base = d.subtotal if d.subtotal is not None else line_sum(record.line_items)
    if base is None:
        return None
    for name in _ADDED:
        if getattr(t.printed, name) is not None and getattr(d, name) is None:
            return None
    return base + sum((getattr(d, n) or Decimal(0) for n in _ADDED), Decimal(0))


def check_grand_total(record: InvoiceRecord) -> list[InvoiceFinding]:
    t = record.totals
    if t is None or t.derived.total is None:
        return []
    computed = computed_total(record)
    if computed is None or not _off(computed, t.derived.total):
        return []
    return [_finding(
        InvoiceCheck.GRAND_TOTAL, Severity.ERROR,
        "The subtotal, taxes, cess and round-off don't add up to the total.",
        "totals", "total", t.printed.total.citation, computed=money(computed),
    )]  # fmt: skip


def expected_tax(record: InvoiceRecord, name: str) -> tuple[Decimal, int] | None:
    """
    A tax's amount computed from its rate: line by line from each line's
    rate (half of it for CGST and SGST), else from the rate printed with
    the tax and the subtotal. With the number of roundings it allows.
    """
    share = Decimal(2) if name in ("cgst", "sgst") else Decimal(1)
    lines = record.line_items
    if (
        name != "cess"
        and lines
        and all(
            i.derived.tax_rate is not None and i.derived.amount is not None
            for i in lines
        )
    ):
        total = sum(
            (money(i.derived.amount * i.derived.tax_rate / 100 / share) for i in lines),
            Decimal(0),
        )
        return total, len(lines)
    t = record.totals
    rate = getattr(t.derived, f"{name}_rate")
    base = t.derived.subtotal if t.derived.subtotal is not None else line_sum(lines)
    if rate is None or base is None:
        return None
    return money(base * rate / 100), 1


def check_tax_amounts(record: InvoiceRecord) -> list[InvoiceFinding]:
    t = record.totals
    if t is None:
        return []
    found = []
    for name in ("cgst", "sgst", "igst", "cess"):
        printed = getattr(t.printed, name)
        if printed is None:
            continue
        amount = getattr(t.derived, name)
        if amount is None:
            found.append(
                _finding(
                    InvoiceCheck.TAX_AMOUNT,
                    Severity.ERROR,
                    f"The {name.upper()} amount cannot be read.",
                    "totals",
                    name,
                    printed.citation,
                )
            )
            continue
        expected = expected_tax(record, name)
        if expected is None:
            continue
        value, roundings = expected
        if _off(value, amount, TOLERANCE * roundings):
            found.append(_finding(
                InvoiceCheck.TAX_AMOUNT, Severity.ERROR,
                f"The {name.upper()} is not its rate times the taxable amount.",
                "totals", name, getattr(t.printed, name).citation,
                computed=money(value),
            ))  # fmt: skip
    return found


# A rate as an invoice prints one beside a tax: a number and "%".
_PRINTED_RATE = re.compile(r"(?<![\d.])\d+(?:\.\d+)?\s*%")


def check_tax_rates(record: InvoiceRecord) -> list[InvoiceFinding]:
    """
    A tax whose cited lines print a rate must be read with it. Without it
    the tax check may have no rate to work the tax out from (when the lines
    print none), and then it doesn't run at all: a rate left out would
    silently leave the tax unchecked.
    """
    t = record.totals
    if t is None:
        return []
    found = []
    for name in ("cgst", "sgst", "igst", "cess"):
        amount = getattr(t.printed, name)
        if amount is None:
            continue
        rate = getattr(t.derived, f"{name}_rate")
        lines = cited(record, amount.citation)
        if amount.rate and rate is None:
            found.append(
                _finding(
                    InvoiceCheck.TAX_RATE,
                    Severity.ERROR,
                    f"The {name.upper()} rate is not a usable percentage.",
                    "totals",
                    f"{name}.rate",
                    amount.citation,
                )
            )
        elif not amount.rate and lines and _PRINTED_RATE.search(" ".join(lines)):
            found.append(_finding(
                InvoiceCheck.TAX_RATE, Severity.ERROR,
                f"The {name.upper()}'s lines print a rate the reading left out.",
                "totals", f"{name}.rate", amount.citation,
            ))  # fmt: skip
        elif expected_tax(record, name) is None:
            found.append(
                _finding(
                    InvoiceCheck.TAX_RATE,
                    Severity.FLAG,
                    f"The {name.upper()} lacks a usable rate or taxable base.",
                    "totals",
                    f"{name}.rate",
                    amount.citation,
                )
            )
    return found


# -------------------------------------------------------------------
# 7. GSTIN
# -------------------------------------------------------------------
def check_gstins(record: InvoiceRecord) -> list[InvoiceFinding]:
    found = []
    for name in ("vendor", "buyer"):
        part = getattr(record, name)
        if part is None or part.printed.gstin is None:
            continue
        problem = gstin_problem(part.derived.gstin)
        if problem:
            found.append(_finding(
                InvoiceCheck.GSTIN, Severity.ERROR,
                f"The {name}'s GSTIN has {problem}."
                if problem.startswith(("a ", "an "))
                else f"The {name}'s GSTIN is {problem}.",
                name, "gstin", part.printed.gstin.citation,
            ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 8. Intra-state or inter-state supply
# -------------------------------------------------------------------
def _taxed(value: Decimal | None) -> bool:
    return value is not None and value != 0


def supply_states(record: InvoiceRecord) -> tuple[str | None, str | None]:
    """The vendor's state code and the place of supply's (else the buyer's)."""
    vendor = record.vendor.derived.state_code if record.vendor else None
    place = record.details.derived.place_of_supply_code if record.details else None
    if place is None and record.buyer is not None:
        place = record.buyer.derived.state_code
    return vendor, place


def check_supply(record: InvoiceRecord) -> list[InvoiceFinding]:
    t = record.totals
    if t is None:
        return []
    d = t.derived
    cgst, sgst, igst = _taxed(d.cgst), _taxed(d.sgst), _taxed(d.igst)
    if not (cgst or sgst or igst):
        return []
    found = []

    def flag(message, field, **details):
        printed = getattr(t.printed, field) if field else None
        found.append(_finding(
            InvoiceCheck.SUPPLY, Severity.FLAG, message, "totals", field,
            printed.citation if printed is not None else None, **details,
        ))  # fmt: skip

    if (cgst or sgst) and igst:
        flag("The invoice charges both CGST/SGST and IGST.", "igst")
    if cgst != sgst:
        flag("CGST and SGST are charged together, or not at all.", "cgst")
    elif cgst and sgst and _off(d.cgst, d.sgst):
        flag("CGST and SGST are not equal halves.", "sgst")
    vendor, place = supply_states(record)
    if vendor is not None and place is not None:
        if vendor == place and igst:
            flag("IGST is charged on a supply within one state.", "igst",
                 vendor_state=vendor, place_of_supply=place)  # fmt: skip
        if vendor != place and (cgst or sgst):
            flag("CGST and SGST are charged on a supply between states.", "cgst",
                 vendor_state=vendor, place_of_supply=place)  # fmt: skip
    return found


# -------------------------------------------------------------------
# 8b. Names and states read as the page prints them
# -------------------------------------------------------------------
# Markup a page's transcription writes around text (a Markdown heading,
# emphasis, a quote, a table's cell bar), which no invoice prints in a name:
# "# Green Leaf Grocers" is the transcription's heading, not the name.
_MARKUP = re.compile(r"^\s*(?:#+|>|\||\*+|_{2,}|`+)|(?:\*+|_{2,}|`+|\|)\s*$")
# The labels an invoice prints before a party's name. A name that is one of
# them alone ("Bill To:"), or any text ending in a colon, is the label read
# in place of the name.
_PARTY_LABELS = re.compile(
    r"^(?:bill(?:ed)?|sold|ship(?:ped)?|deliver(?:ed)?|invoice[ds]?|issued|"
    r"supplied|charged)\s+(?:to|by)$|^(?:buyer|customer|client|consignee|"
    r"recipient|purchaser|vendor|seller|supplier|from|to|name|party|"
    r"billing|shipping)(?:\s+(?:name|details|address))?$",
    re.IGNORECASE,
)


def name_problem(text: str) -> str | None:
    """Why a party's name as read is not a name (None when it may be one)."""
    if _MARKUP.search(text):
        return "markup"
    bare = " ".join(text.split())
    if bare.endswith(":") or _PARTY_LABELS.match(bare.rstrip(":. ")):
        return "label"
    return None


def check_party_names(record: InvoiceRecord) -> list[InvoiceFinding]:
    found = []
    for part in ("vendor", "buyer"):
        holder = getattr(record, part)
        name = holder.printed.name if holder is not None else None
        if name is None:
            continue
        problem = name_problem(name.text)
        if problem == "markup":
            message = (
                f"The {part}'s name carries markup the page's transcription "
                "added, not the name as printed."
            )
        elif problem == "label":
            message = f"The {part}'s name is a label, not a name."
        else:
            continue
        found.append(_finding(
            InvoiceCheck.PARTY_NAME, Severity.ERROR, message, part, "name",
            name.citation, problem=problem,
        ))  # fmt: skip
    return found


def check_states(record: InvoiceRecord) -> list[InvoiceFinding]:
    """
    A printed state, or place of supply, must name one state (by its name or
    its two-digit code, as code reads it to find the supply's states): a
    city or an address read as the state names none.
    """
    found = []
    for part, field in (("vendor", "state"), ("buyer", "state"),
                        ("details", "place_of_supply")):  # fmt: skip
        holder = getattr(record, part)
        printed = getattr(holder.printed, field) if holder is not None else None
        if printed is None or state_code(printed.text) is not None:
            continue
        what = "place of supply" if field == "place_of_supply" else f"{part}'s state"
        found.append(_finding(
            InvoiceCheck.STATE, Severity.ERROR,
            f"The {what} as read names no state.", part, field, printed.citation,
        ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 9-10. Dates
# -------------------------------------------------------------------
def check_dates(record: InvoiceRecord, today: date | None) -> list[InvoiceFinding]:
    if record.details is None:
        return []
    found = []
    p, d = record.details.printed, record.details.derived
    for field in ("invoice_date", "due_date"):
        printed = getattr(p, field)
        value = getattr(d, field)
        if printed is not None and value is None:
            found.append(_finding(
                InvoiceCheck.DATES, Severity.FLAG,
                f"The {field.replace('_', ' ')} can't be read as a date.",
                "details", field, printed.citation,
            ))  # fmt: skip
        elif value is not None and today is not None and field == "invoice_date":
            if value > today:
                found.append(_finding(
                    InvoiceCheck.DATES, Severity.FLAG,
                    "The invoice date is in the future.",
                    "details", field, printed.citation,
                ))  # fmt: skip
    if d.invoice_date and d.due_date and d.due_date < d.invoice_date:
        found.append(_finding(
            InvoiceCheck.DUE_DATE, Severity.FLAG,
            "The due date is before the invoice date.",
            "details", "due_date", p.due_date.citation,
        ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 11. What must be present
# -------------------------------------------------------------------
REQUIRED = {
    InvoiceType.TAX_INVOICE: (
        ("details", "invoice_number"),
        ("details", "invoice_date"),
        ("vendor", "name"),
        ("vendor", "gstin"),
        ("buyer", "name"),
        ("totals", "total"),
    ),
    InvoiceType.RECEIPT: (
        ("details", "invoice_date"),
        ("vendor", "name"),
        ("totals", "total"),
    ),
}


def check_required(record: InvoiceRecord) -> list[InvoiceFinding]:
    found = []
    for part, field in REQUIRED.get(record.document.type, ()):
        holder = getattr(record, part)
        if holder is None or getattr(holder.printed, field) is None:
            found.append(_finding(
                InvoiceCheck.REQUIRED, Severity.ERROR,
                f"The {part}'s {field.replace('_', ' ')} was not read.",
                part, field,
            ))  # fmt: skip
    return found


# -------------------------------------------------------------------
# 12. Duplicate invoice numbers across the organisation's invoices
# -------------------------------------------------------------------
def _key(text: str | None) -> str | None:
    if text is None:
        return None
    k = "".join(unicodedata.normalize("NFKC", text).casefold().split())
    return k or None


def same_vendor(a_gstin, a_name, b_gstin, b_name) -> bool:
    """
    By GSTIN when both have one, else by the vendor's match key, the one
    filing files by (domains/finance/filing.py): "Acme Pvt Ltd" and "ACME
    Private Limited" are one vendor.
    """
    if a_gstin and b_gstin:
        return a_gstin == b_gstin
    from domains.finance.filing import FILING

    a = FILING.match_key(a_name) if a_name else None
    return a is not None and a == (FILING.match_key(b_name) if b_name else None)


def peer_of(record: InvoiceRecord) -> InvoicePeer:
    """What another invoice's duplicate check needs of this one."""
    v, d = record.vendor, record.details
    return InvoicePeer(
        document_id=record.document.document_id,
        vendor_gstin=v.derived.gstin if v else None,
        vendor_name=v.printed.name.text if v and v.printed.name else None,
        invoice_number=d.printed.invoice_number.text
        if d and d.printed.invoice_number
        else None,
    )


def check_duplicates(
    record: InvoiceRecord, peers: list[InvoicePeer] | None
) -> list[InvoiceFinding]:
    me = peer_of(record)
    number = _key(me.invoice_number)
    if number is None:
        return []
    found = []
    for peer in peers or []:
        if peer.document_id == me.document_id or _key(peer.invoice_number) != number:
            continue
        if same_vendor(
            me.vendor_gstin, me.vendor_name, peer.vendor_gstin, peer.vendor_name
        ):
            found.append(_finding(
                InvoiceCheck.DUPLICATE, Severity.FLAG,
                "Another invoice has the same number from the same vendor.",
                "details", "invoice_number",
                record.details.printed.invoice_number.citation,
                other_document=peer.document_id,
            ))  # fmt: skip
    return found


def validate(
    record: InvoiceRecord,
    *,
    today: date | None = None,
    peers: list[InvoicePeer] | None = None,
) -> list[InvoiceFinding]:
    """Every check, in order. A type that isn't parsed has nothing to check."""
    if record.document.type is InvoiceType.OTHER:
        return []
    return [
        *check_source_text(record),
        *check_text_layer(record),
        *check_line_totals(record),
        *check_subtotal(record),
        *check_grand_total(record),
        *check_tax_amounts(record),
        *check_tax_rates(record),
        *check_gstins(record),
        *check_supply(record),
        *check_party_names(record),
        *check_states(record),
        *check_dates(record, today),
        *check_required(record),
        *check_duplicates(record, peers),
    ]


__all__ = [
    "InvoiceCheck",
    "InvoiceFinding",
    "InvoicePeer",
    "computed_total",
    "line_sum",
    "peer_of",
    "validate",
]
