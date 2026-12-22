"""
The facts of a folder's summary, computed by code from the folder's
invoice records. Nothing here is inferred: every fact is an amount or a
date code derived from a printed value (domains/finance/derive.py), or a
count, a sum or an ordering of those. See docs/adr/0018-domain-packs.md.

Rules:
- Invoices are ordered by their invoice date; an undated one goes last,
  is labelled undated, and is left out of the totals by month.
- Every sum is worked out with Decimal from the derived amounts and cites
  every line it was worked out from (document number, page and lines), as
  the chat's sums do. An amount that wasn't read as a number is never
  guessed: the invoice is counted as having none.
- Totals are grouped by vendor (the name as printed, compared without
  case or extra spaces), by month of the invoice date, and by tax head
  (CGST, SGST, IGST, cess).
- An invoice awaiting review is included, and counted as flagged. One the
  duplicate check flagged (LC-48) is included and counted: whether it is a
  real second invoice is for a person to decide, not code. Spend leaves
  out the later uploads of such a pair, so what they add to the total is
  worked out apart, by the same rule (domains/finance/duplicates.py).
- A file uploaded twice counts once (the database query keeps one copy).
"""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from domains.finance.currency import currency, by_currency
from domains.finance.duplicates import flagged, later_duplicates
from domains.finance.record import InvoiceRecord, InvoiceType
from record.common import Citation

FINISHED = ("checks_passed", "needs_review", "verified")
TAX_HEADS = (("cgst", "CGST"), ("sgst", "SGST"), ("igst", "IGST"), ("cess", "Cess"))
NO_VENDOR = "Vendor not read"


@dataclass(frozen=True)
class SummaryInput:
    """One of the folder's documents, as the summary job reads it."""

    document_id: str
    name: str  # the uploaded file's name
    uploaded_at: datetime
    status: str | None  # insights.status; None when there is no job yet
    record: InvoiceRecord | None  # the reviewed view


@dataclass(frozen=True)
class Source:
    """Where an amount is printed: document number (D1, ... in date order), page, lines."""

    doc: int
    page: int
    first_line: int
    last_line: int
    document_id: str = ""

    @property
    def lines(self) -> str:
        if self.first_line == self.last_line:
            return f"{self.first_line}"
        return f"{self.first_line}-{self.last_line}"

    def text(self) -> str:
        return f"D{self.doc} p{self.page}:{self.lines}"


@dataclass(frozen=True)
class Amount:
    value: Decimal
    source: Source
    currency: str


@dataclass
class Entry:
    """One invoice or receipt of the folder, numbered in date order."""

    number: int
    document_id: str
    name: str
    type: InvoiceType
    date: date | None
    status: str
    record: InvoiceRecord = field(repr=False)
    vendor: str | None = None
    invoice_number: str | None = None
    total: Amount | None = None
    taxes: dict[str, Amount] = field(default_factory=dict)
    duplicate: bool = False

    @property
    def awaiting(self) -> bool:
        return self.status == "needs_review"

    def source(self, citation: Citation) -> Source:
        return Source(
            self.number,
            citation.page,
            citation.first_line,
            citation.last_line,
            self.document_id,
        )


@dataclass
class Group:
    """A sum of amounts, with every amount it was worked out from."""

    label: str
    amounts: list[Amount] = field(default_factory=list)

    def split(self) -> list["Group"]:
        return [
            Group(self.label, items)
            for items in by_currency(self.amounts, lambda a: a.currency).values()
        ]

    @property
    def currency(self) -> str:
        codes = {a.currency for a in self.amounts}
        if len(codes) > 1:
            raise ValueError("Split totals by currency before adding amounts")
        return next(iter(codes), "INR")

    @property
    def total(self) -> Decimal:
        if len({a.currency for a in self.amounts}) > 1:
            raise ValueError("Cannot add amounts in different currencies")
        return sum((a.value for a in self.amounts), Decimal("0"))

    @property
    def count(self) -> int:
        return len(self.amounts)

    @property
    def sources(self) -> list[Source]:
        return [a.source for a in self.amounts]


@dataclass
class Facts:
    documents: list[Entry]  # date order, undated last
    not_included: int  # still processing, stopped, failed, or not read yet
    total: Group  # every invoice total read as a number
    by_vendor: list[Group]
    by_month: list[Group]
    by_tax: list[Group]
    # The part of `total` that repeats an earlier upload here: Spend leaves
    # it out.
    repeated: Group

    @property
    def totals(self) -> list[Group]:
        return self.total.split()

    @property
    def explicit_currency(self) -> bool:
        return any(g.currency != "INR" for g in self.totals + self.by_tax)

    def display(self, group: Group) -> str:
        return (group.currency + " " if self.explicit_currency else "") + money(
            group.total
        )

    @property
    def invoices(self) -> list[Entry]:
        return [d for d in self.documents if d.type is not InvoiceType.OTHER]

    @property
    def others(self) -> int:
        return sum(d.type is InvoiceType.OTHER for d in self.documents)

    @property
    def dated(self) -> list[Entry]:
        return [d for d in self.invoices if d.date is not None]

    @property
    def undated(self) -> int:
        return sum(d.date is None for d in self.invoices)

    @property
    def no_total(self) -> int:
        return sum(d.total is None for d in self.invoices)

    @property
    def awaiting(self) -> int:
        return sum(d.awaiting for d in self.documents)

    @property
    def duplicates(self) -> int:
        return sum(d.duplicate for d in self.documents)

    @property
    def first(self) -> date | None:
        return self.dated[0].date if self.dated else None

    @property
    def last(self) -> date | None:
        return self.dated[-1].date if self.dated else None


def money(value: Decimal) -> str:
    """An amount as the summary writes it: to the paisa, no grouping."""
    return f"{value:.2f}"


def month_label(d: date) -> str:
    return f"{d:%B %Y}"


def _vendor(record: InvoiceRecord) -> str | None:
    v = record.vendor
    if v is None or v.printed.name is None:
        return None
    return " ".join(v.printed.name.text.split()) or None


def _amount(entry: Entry, which: str) -> Amount | None:
    totals = entry.record.totals
    if totals is None:
        return None
    printed = getattr(totals.printed, which)
    value = getattr(totals.derived, which)
    if printed is None or value is None:
        return None
    return Amount(value, entry.source(printed.citation), currency(entry.record))


def _entry(number: int, item: SummaryInput) -> Entry:
    record = item.record
    details = record.details
    entry = Entry(
        number=number,
        document_id=item.document_id,
        name=item.name,
        type=record.document.type,
        date=details.derived.invoice_date if details else None,
        status=item.status,
        record=record,
    )
    if record.document.type is InvoiceType.OTHER:
        return entry
    entry.vendor = _vendor(record)
    number_text = details.printed.invoice_number if details else None
    entry.invoice_number = number_text.text if number_text else None
    entry.total = _amount(entry, "total")
    for key, _ in TAX_HEADS:
        amount = _amount(entry, key)
        if amount is not None:
            entry.taxes[key] = amount
    entry.duplicate = flagged(record)
    return entry


def _order(inputs: list[SummaryInput]) -> list[SummaryInput]:
    """Dated first by invoice date, then undated; upload order among equals."""

    def key(i: SummaryInput):
        d = i.record.details
        on = d.derived.invoice_date if d else None
        return (on is None, on or date.min, i.uploaded_at, i.document_id)

    return sorted(inputs, key=key)


def _repeated(usable: list[SummaryInput], documents: list[Entry]) -> Group:
    """The totals of the later uploads of each flagged pair, in date order."""
    uploads = sorted(usable, key=lambda i: (i.uploaded_at, i.document_id))
    later = later_duplicates(
        (i.document_id, i.record)
        for i in uploads
        if i.record.document.type is not InvoiceType.OTHER
    )
    return Group(
        "Possible duplicates",
        [d.total for d in documents if d.document_id in later and d.total],
    )


def build_facts(inputs: list[SummaryInput]) -> Facts:
    usable = [i for i in inputs if i.status in FINISHED and i.record is not None]
    documents = [_entry(n, i) for n, i in enumerate(_order(usable), start=1)]
    total = Group("All invoices")
    vendors: dict[str, Group] = {}
    months: dict[tuple[int, int], Group] = {}
    taxes = {key: Group(label) for key, label in TAX_HEADS}
    for d in documents:
        for key, amount in d.taxes.items():
            taxes[key].amounts.append(amount)
        if d.total is None:
            continue
        total.amounts.append(d.total)
        vkey = d.vendor.casefold() if d.vendor else ""
        vendors.setdefault(vkey, Group(d.vendor or NO_VENDOR)).amounts.append(d.total)
        if d.date is not None:
            months.setdefault(
                (d.date.year, d.date.month), Group(month_label(d.date))
            ).amounts.append(d.total)
    return Facts(
        documents=documents,
        not_included=len(inputs) - len(usable),
        total=total,
        # The largest first; a tie by name, so the order never depends on
        # the upload order.
        by_vendor=sorted(
            (g for v in vendors.values() for g in v.split()),
            key=lambda g: (g.currency, -g.total, g.label),
        ),
        by_month=[g for k in sorted(months) for g in months[k].split()],
        by_tax=[g for tax in taxes.values() for g in tax.split()],
        repeated=_repeated(usable, documents),
    )
