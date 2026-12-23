"""
The synthetic invoice dataset: fictional vendors, buyers, tax invoices and
receipts, printed by code with their answer keys and expected
transcriptions, written to scripts/evals/finance/dataset/. Run from
scripts/src:

    python -m dataset.invoices

The output is committed; a test rebuilds it and fails on any difference.
Every amount is worked out here from the quantities, prices and rates,
with Decimal arithmetic rounded half up to the paisa, written out apart
from the pack's own code (domains/finance/derive.py), so the keys check
that code rather than repeat it. A few documents are printed wrong on
purpose, each to fail one check; `expected_signals` names it.

The GSTINs are made up: the right format and check character, for
businesses that don't exist.
"""

import json
import sys
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from dataset.layout import Line, Row, Table, Title, page_markdown
from dataset.render import page_images, pdf_bytes, scanned_pdf

DATASET_DIR = Path(__file__).resolve().parents[2] / "evals" / "finance" / "dataset"
FOOTER = "SYNTHETIC TEST DOCUMENT - fictional businesses, not a real invoice."
CONTENT_TYPES = {"pdf": "application/pdf", "scan_pdf": "application/pdf",
                 "png": "image/png"}  # fmt: skip
CENT = Decimal("0.01")
_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def gstin(state: str, pan: str, entity: str = "1") -> str:
    """A made-up GSTIN with the scheme's check character."""
    body = f"{state}{pan}{entity}Z"
    total = 0
    for i, ch in enumerate(body):
        product = _CHARS.index(ch) * (2 if i % 2 else 1)
        total += product // 36 + product % 36
    return body + _CHARS[(36 - total % 36) % 36]


def inr(value: Decimal) -> str:
    """An amount in Indian digit grouping: 1,18,000.00."""
    sign = "-" if value < 0 else ""
    whole, _, paise = f"{abs(value):.2f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        whole = ",".join([head, *groups, tail]) if head else ",".join([*groups, tail])
    return f"{sign}{whole}.{paise}"


def rate_text(rate: Decimal) -> str:
    return f"{rate.normalize():f}%"


# -------------------------------------------------------------------
# Businesses and folders
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Party:
    name: str
    address: str
    state: str  # the state as printed, e.g. "Karnataka (29)"
    state_code: str
    gstin: str | None


KAVERI = Party("Kaveri Office Supplies Pvt. Ltd.", "14 Residency Road, Bengaluru 560025",
               "Karnataka (29)", "29", gstin("29", "AAKCK4821M"))  # fmt: skip
LOTUS = Party("Lotus Print House", "Plot 7, Bhosari MIDC, Pune 411026",
              "Maharashtra (27)", "27", gstin("27", "AAFFL3307Q"))  # fmt: skip
NIMBUS = Party("Nimbus Cloud Services LLP", "Unit 402, Nehru Place, New Delhi 110019",
               "Delhi (07)", "07", gstin("07", "AATFN9154H"))  # fmt: skip
DECCAN = Party("Deccan Steel Traders", "22 Ranigunj Market, Secunderabad 500003",
               "Telangana (36)", "36", gstin("36", "ABHPD6620K"))  # fmt: skip
MYSORE = Party("Mysore Electricals & Hardware", "88 Sayyaji Rao Road, Mysuru 570001",
               "Karnataka (29)", "29", gstin("29", "AAOPM1185C"))  # fmt: skip
GREEN_LEAF = Party("Green Leaf Grocers", "3 Market Lane, Jayanagar, Bengaluru 560041",
                   "Karnataka", "29", None)  # fmt: skip
ANNAPURNA = Party("Annapurna Caterers", "51 Gandhi Bazaar, Basavanagudi, Bengaluru 560004",
                  "Karnataka (29)", "29", gstin("29", "ACVPA7741F"))  # fmt: skip
SHARMA = Party("Sharma Hardware Stores", "5 Avenue Road, Bengaluru 560002",
               "Karnataka (29)", "29", gstin("29", "AAXPS2213L"))  # fmt: skip

FOLDERS = [
    {"key": "sharma", "name": "Sharma Hardware Stores - purchases"},
    {"key": "home", "name": "Household receipts"},
]


# -------------------------------------------------------------------
# A document's content
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Item:
    description: str
    quantity: Decimal
    unit_price: Decimal
    rate: Decimal | None = None  # the line's GST rate, if printed on the line
    hsn: str | None = None
    amount: Decimal | None = None  # printed amount when not qty x price (a fault)

    @property
    def computed(self) -> Decimal:
        return money(self.quantity * self.unit_price)

    @property
    def printed_amount(self) -> Decimal:
        return self.amount if self.amount is not None else self.computed


@dataclass(frozen=True)
class Doc:
    id: str
    folder: str
    type: str  # tax_invoice | receipt
    file_format: str  # pdf | scan_pdf | png
    vendor: Party
    buyer: Party | None
    number: str
    date_text: str
    on: date
    items: list[Item]
    due_text: str | None = None
    due: date | None = None
    place: str | None = None  # place of supply as printed
    place_code: str | None = None
    # Taxes: by line rate ("lines") or one rate on the subtotal (a Decimal).
    tax_rate: Decimal | None = None
    igst: bool = False  # charge IGST, whatever the states
    round_to_rupee: bool = False
    # Printed amounts that differ from the computed ones (faults): a tax or
    # the subtotal printed as given, or total_plus added to the total.
    printed: dict = field(default_factory=dict)
    items_per_page: int = 99
    layout: str = "invoice"  # invoice | receipt
    paper: str = "a4"
    split: str = "test"
    cases: list[str] = field(default_factory=list)
    notes: str = ""
    expected_signals: list[str] = field(default_factory=list)
    # The invoice layout's title and its number and date labels, when the
    # bill prints its own (a pharmacy's or a hospital's bill).
    title: str | None = None
    labels: tuple[str, str] = ("Invoice No", "Invoice Date")

    @property
    def file_name(self) -> str:
        ext = {"pdf": "pdf", "scan_pdf": "pdf", "png": "png"}[self.file_format]
        return f"{self.id}_{self.type}.{ext}"

    # --- amounts ------------------------------------------------------
    def amounts(self) -> dict[str, Decimal | None]:
        """Every total as printed (faults included), worked out here."""
        sub = sum((i.printed_amount for i in self.items), Decimal(0))
        taxes: dict[str, Decimal | None] = {"cgst": None, "sgst": None, "igst": None}
        rates: dict[str, Decimal | None] = {"cgst": None, "sgst": None, "igst": None}
        if self.tax_rate is not None or any(i.rate is not None for i in self.items):
            if self.tax_rate is not None:
                whole = self.tax_rate
                if self.igst:
                    taxes["igst"] = money(sub * whole / 100)
                    rates["igst"] = whole
                else:
                    half = money(sub * whole / 200)
                    taxes["cgst"] = taxes["sgst"] = half
                    rates["cgst"] = rates["sgst"] = whole / 2
            elif self.igst:
                taxes["igst"] = sum(
                    (money(i.printed_amount * i.rate / 100) for i in self.items),
                    Decimal(0),
                )
            else:
                half = sum(
                    (money(i.printed_amount * i.rate / 200) for i in self.items),
                    Decimal(0),
                )
                taxes["cgst"] = taxes["sgst"] = half
        for k, v in self.printed.items():
            if k in taxes:
                taxes[k] = v
        before = sub + sum((v for v in taxes.values() if v is not None), Decimal(0))
        round_off = None
        if self.round_to_rupee:
            round_off = before.quantize(Decimal(1), rounding=ROUND_HALF_UP) - before
        total = before + (round_off or 0) + self.printed.get("total_plus", 0)
        out = {"subtotal": sub, **taxes, "round_off": round_off, "total": total}
        out.update(
            {k: v for k, v in self.printed.items() if k in ("subtotal", "total")}
        )
        out.update({f"{k}_rate": v for k, v in rates.items()})
        return out


# -------------------------------------------------------------------
# What the key records about a printed line
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Value:
    """A printed value: path such as vendor.name, details.due_date, totals.cgst."""

    path: str
    text: str
    rate: str | None = None


@dataclass(frozen=True)
class LineValue:
    item: Item
    cells: dict  # field -> printed text


def _party_lines(label: str | None, role: str, p: Party) -> list:
    lines = []
    if label:
        lines.append(Line(label))
    lines.append(Line(p.name, [Value(f"{role}.name", p.name)]))
    lines.append(Line(p.address, [Value(f"{role}.address", p.address)]))
    if p.gstin:
        lines.append(Line(f"GSTIN: {p.gstin}", [Value(f"{role}.gstin", p.gstin)]))
    lines.append(Line(f"State: {p.state}", [Value(f"{role}.state", p.state)]))
    return lines


def _items_table(doc: Doc, items: list[Item], start: int) -> Table:
    with_hsn = any(i.hsn for i in items)
    with_rate = any(i.rate is not None for i in items)
    header = ["#", "Description"]
    if with_hsn:
        header.append("HSN/SAC")
    header += ["Qty", "Rate"]
    if with_rate:
        header.append("GST %")
    header.append("Amount")
    rows = []
    for n, item in enumerate(items, start=start):
        qty = f"{item.quantity.normalize():f}"
        price = inr(item.unit_price)
        amount = inr(item.printed_amount)
        cells = [str(n), item.description]
        values = {"description": item.description, "quantity": qty,
                  "unit_price": price, "amount": amount}  # fmt: skip
        if with_hsn:
            cells.append(item.hsn or "")
            values["hsn_sac"] = item.hsn
        cells += [qty, price]
        if with_rate:
            r = rate_text(item.rate) if item.rate is not None else ""
            cells.append(r)
            values["tax_rate"] = r or None
        cells.append(amount)
        rows.append(Row(cells, [LineValue(item, values)]))
    return Table(header, rows)


_TOTAL_LABELS = {"subtotal": "Sub Total", "cgst": "CGST", "sgst": "SGST",
                 "igst": "IGST", "round_off": "Round Off", "total": "Grand Total"}  # fmt: skip


def _totals_table(doc: Doc) -> Table:
    a = doc.amounts()
    rows = []
    for key in ("subtotal", "cgst", "sgst", "igst", "round_off", "total"):
        value = a[key]
        if value is None or (key == "round_off" and value == 0):
            continue
        label = _TOTAL_LABELS[key]
        rate = a.get(f"{key}_rate")
        rate_str = None
        if rate is not None:
            rate_str = rate_text(rate)
            label = f"{label} @ {rate_str}"
        text = inr(value)
        if key == "total":
            text = f"Rs. {text}"
        rows.append(Row([label, text], [Value(f"totals.{key}", text, rate_str)]))
    return Table(["Summary", "Amount"], rows)


def _invoice_pages(doc: Doc) -> list[list]:
    title = doc.title or ("TAX INVOICE" if doc.type == "tax_invoice" else "RECEIPT")
    number, dated = doc.labels
    head = [Title(title, [])]
    head += _party_lines(None, "vendor", doc.vendor)
    head += [
        Line(f"{number}: {doc.number}", [Value("details.invoice_number", doc.number)]),
        Line(f"{dated}: {doc.date_text}", [Value("details.invoice_date", doc.date_text)]),
    ]  # fmt: skip
    if doc.due_text:
        head.append(
            Line(f"Due Date: {doc.due_text}", [Value("details.due_date", doc.due_text)])
        )
    if doc.place:
        head.append(Line(f"Place of Supply: {doc.place}",
                         [Value("details.place_of_supply", doc.place)]))  # fmt: skip
    if doc.buyer is not None:
        head += _party_lines("Bill To:", "buyer", doc.buyer)
    chunks = [doc.items[i : i + doc.items_per_page]
              for i in range(0, len(doc.items), doc.items_per_page)]  # fmt: skip
    pages = []
    start = 1
    for n, chunk in enumerate(chunks):
        blocks = []
        if n == 0:
            blocks.append(_Group(head))
        else:
            blocks.append(Line(f"{number}: {doc.number} (continued)"))
        blocks.append(_items_table(doc, chunk, start))
        start += len(chunk)
        if n == len(chunks) - 1:
            blocks.append(_totals_table(doc))
            blocks.append(Line("Thank you for your business."))
        pages.append(blocks)
    return pages


def _receipt_pages(doc: Doc) -> list[list]:
    head = [Title(doc.vendor.name, [Value("vendor.name", doc.vendor.name)])]
    head.append(Line(doc.vendor.address, [Value("vendor.address", doc.vendor.address)]))
    if doc.vendor.gstin:
        head.append(Line(f"GSTIN: {doc.vendor.gstin}",
                         [Value("vendor.gstin", doc.vendor.gstin)]))  # fmt: skip
    head += [
        Line("CASH RECEIPT"),
        Line(f"Bill No: {doc.number}", [Value("details.invoice_number", doc.number)]),
        Line(f"Date: {doc.date_text}", [Value("details.invoice_date", doc.date_text)]),
    ]
    return [[
        _Group(head),
        _items_table(doc, doc.items, 1),
        _totals_table(doc),
        Line("Paid by: UPI"),
        Line("Thank you, visit again!"),
    ]]  # fmt: skip


@dataclass
class _Group:
    """Lines printed together, with no blank line between them."""

    lines: list

    def markdown(self):
        return [pair for line in self.lines for pair in line.markdown()]

    def html(self):
        return "\n".join(line.html() for line in self.lines)


def page_blocks(doc: Doc) -> list[list]:
    pages = _receipt_pages(doc) if doc.layout == "receipt" else _invoice_pages(doc)
    return [page + [Line(FOOTER, style="footer")] for page in pages]


# -------------------------------------------------------------------
# The documents
# -------------------------------------------------------------------
D = Decimal

_STATIONERY = [
    Item("A4 copier paper, 75 gsm (ream)", D(20), D("265.00"), D(12), "4802"),
    Item("Ball pens, blue (box of 10)", D(15), D("95.00"), D(18), "9608"),
    Item("Box files, foolscap", D(12), D("142.50"), D(18), "4820"),
    Item("Stapler No. 10 with pins", D(6), D("118.00"), D(18), "8472"),
]
_PRINTING = [
    Item(f"{what}", D(q), D(p), D(r), h)
    for what, q, p, r, h in [
        ("Visiting cards, 300 gsm (box of 100)", 10, "180.00", 12, "4911"),
        ("Letterheads, A4, 2 colour", 1000, "3.25", 12, "4911"),
        ("Envelopes, DL, printed", 500, "2.10", 12, "4817"),
        ("Bill books, duplicate, 50 sets", 40, "85.00", 12, "4820"),
        ("Pamphlets, A5, 4 colour", 2000, "1.45", 12, "4911"),
        ("Stickers, die cut, 2 inch", 1500, "0.95", 18, "4821"),
        ("Rubber stamp, self inking", 3, "425.00", 18, "9611"),
        ("Banner, flex, 6 x 3 ft", 2, "540.00", 18, "4911"),
        ("Calendar, wall, 12 sheets", 150, "48.00", 12, "4910"),
        ("Notepads, A5, 50 sheets", 300, "22.50", 12, "4820"),
        ("Carry bags, printed, paper", 1000, "6.80", 18, "4819"),
        ("ID card printing with lanyard", 25, "65.00", 18, "4911"),
        ("Design charges, logo revision", 1, "1500.00", 18, "998391"),
        ("Courier charges", 1, "250.00", 18, "996812"),
    ]
]
_STEEL = [
    Item("MS angle 40 x 40 x 5 mm (kg)", D(320), D("62.40"), None, "7216"),
    Item("MS flat 50 x 6 mm (kg)", D(180), D("61.75"), None, "7211"),
    Item("GI wire 12 gauge (kg)", D(45), D("88.00"), None, "7217"),
]
_HARDWARE = [
    Item("PVC conduit pipe 20 mm (3 m)", D(50), D("72.00"), D(18), "3917"),
    Item("Modular switch 6A", D(40), D("38.50"), D(18), "8536"),
    Item("Copper wire 1.5 sq mm (90 m coil)", D(4), D("1385.00"), D(18), "8544"),
]

DOCUMENTS = [
    Doc("i01", "sharma", "tax_invoice", "pdf", KAVERI, SHARMA, "KOS/2026-27/0412",
        "14/04/2026", date(2026, 4, 14), _STATIONERY,
        due_text="14/05/2026", due=date(2026, 5, 14), place="Karnataka (29)",
        place_code="29", split="dev",
        cases=["intra_state", "line_rates_mixed", "due_date"],
        notes="A tax invoice within Karnataka: CGST and SGST from each line's rate."),
    Doc("i02", "home", "receipt", "png", GREEN_LEAF, None, "GL-88213",
        "02 May 2026", date(2026, 5, 2),
        [Item("Basmati rice 5 kg", D(1), D("545.00")),
         Item("Toor dal 1 kg", D(2), D("168.00")),
         Item("Sunflower oil 1 L", D(3), D("142.00")),
         Item("Tea powder 500 g", D(1), D("265.00"))],
        layout="receipt", paper="a5", split="dev",
        cases=["receipt_no_gst", "month_name_date", "image_only"],
        notes="A grocery receipt photographed as an image: no GSTIN, no tax."),
    Doc("i03", "sharma", "tax_invoice", "pdf", NIMBUS, SHARMA, "NCS/INV/2026/1187",
        "01/06/2026", date(2026, 6, 1),
        [Item("Cloud backup, 500 GB, June 2026", D(1), D("2400.00"), D(18), "998315"),
         Item("Email accounts (per user per month)", D(8), D("125.00"), D(18), "998315")],
        due_text="15/06/2026", due=date(2026, 6, 15), place="Karnataka (29)",
        place_code="29", igst=True, split="dev",
        cases=["inter_state", "igst", "services_sac"],
        notes="Services from Delhi to Karnataka: IGST."),
    Doc("i04", "sharma", "tax_invoice", "pdf", LOTUS, SHARMA, "LPH/1043",
        "18-06-2026", date(2026, 6, 18), _PRINTING, place="Karnataka (29)",
        place_code="29", igst=True, round_to_rupee=True, items_per_page=9,
        cases=["two_pages", "round_off", "inter_state", "many_lines"],
        notes="A two-page invoice from Maharashtra, its totals on page 2, rounded to the rupee."),
    Doc("i05", "sharma", "tax_invoice", "scan_pdf", DECCAN, SHARMA, "DST-2026-0091",
        "07/07/2026", date(2026, 7, 7), _STEEL, place="Karnataka (29)",
        place_code="29", tax_rate=D(18), igst=True, round_to_rupee=True,
        cases=["scan", "rate_on_subtotal", "fractional_amounts", "round_off"],
        notes="A scanned invoice; the rate is printed with the tax, not on the lines."),
    Doc("i06", "home", "receipt", "pdf", ANNAPURNA, None, "AC/5521",
        "21/07/2026", date(2026, 7, 21),
        [Item("Veg thali", D(4), D("180.00")),
         Item("Masala dosa", D(2), D("95.00")),
         Item("Filter coffee", D(6), D("35.00"))],
        tax_rate=D(5), round_to_rupee=True, layout="receipt", paper="a5",
        cases=["receipt_with_gst", "rate_on_subtotal"],
        notes="A restaurant receipt with CGST and SGST at 2.5% each."),
    Doc("i07", "sharma", "tax_invoice", "pdf", MYSORE, SHARMA, "MEH/26/0733",
        "03/08/2026", date(2026, 8, 3), _HARDWARE, place="Karnataka (29)",
        place_code="29", printed={"total_plus": D(100)},
        cases=["built_to_fail", "wrong_total"],
        expected_signals=["LC-42"],
        notes="The grand total is printed 100.00 too high."),
    Doc("i08", "sharma", "tax_invoice", "pdf", KAVERI, SHARMA, "KOS/2026-27/0598",
        "11/08/2026", date(2026, 8, 11),
        [replace(_STATIONERY[0], quantity=D(10)),
         replace(_STATIONERY[2], amount=D("1719.00")),
         _STATIONERY[3]],
        place="Karnataka (29)", place_code="29",
        cases=["built_to_fail", "line_total"],
        expected_signals=["LC-40"],
        notes="One line's amount is not its quantity times its price."),
    Doc("i09", "sharma", "tax_invoice", "pdf",
        replace(DECCAN, gstin=DECCAN.gstin[:14] + ("A" if DECCAN.gstin[14] != "A" else "B")),
        SHARMA, "DST-2026-0117", "19/08/2026", date(2026, 8, 19), _STEEL[:2],
        place="Karnataka (29)", place_code="29", tax_rate=D(18), igst=True,
        cases=["built_to_fail", "gstin_check_character"],
        expected_signals=["LC-44"],
        notes="The vendor's GSTIN has a wrong check character."),
    Doc("i10", "sharma", "tax_invoice", "pdf", MYSORE, SHARMA, "MEH/26/0802",
        "26/08/2026", date(2026, 8, 26), _HARDWARE[:2], place="Karnataka (29)",
        place_code="29", igst=True,
        cases=["built_to_fail", "igst_within_state"],
        expected_signals=["LC-45"],
        notes="IGST charged on a sale within Karnataka."),
    Doc("i11", "sharma", "tax_invoice", "pdf", NIMBUS, SHARMA, "NCS/INV/2026/1342",
        "01/09/2026", date(2026, 9, 1),
        [Item("Cloud backup, 500 GB, September 2026", D(1), D("2400.00"), D(18), "998315")],
        due_text="25/08/2026", due=date(2026, 8, 25), place="Karnataka (29)",
        place_code="29", igst=True,
        cases=["built_to_fail", "due_before_invoice"],
        expected_signals=["LC-46"],
        notes="The due date is printed before the invoice date."),
    Doc("i12", "sharma", "tax_invoice", "pdf", LOTUS, SHARMA, "LPH/1101",
        "15/09/2026", date(2026, 9, 15), _PRINTING[:3], place="Karnataka (29)",
        place_code="29", igst=True,
        cases=["built_to_fail", "duplicate_number"],
        expected_signals=["LC-48"],
        notes="The same invoice as i13, uploaded twice."),
    Doc("i13", "sharma", "tax_invoice", "scan_pdf", LOTUS, SHARMA, "LPH/1101",
        "15/09/2026", date(2026, 9, 15), _PRINTING[:3], place="Karnataka (29)",
        place_code="29", igst=True,
        cases=["built_to_fail", "duplicate_number", "scan"],
        expected_signals=["LC-48"],
        notes="A scan of i12: the same vendor and number."),
    Doc("i14", "sharma", "tax_invoice", "pdf", KAVERI, SHARMA, "KOS/2026-27/0655",
        "02/10/2026", date(2026, 10, 2), _STATIONERY[1:3], place="Karnataka (29)",
        place_code="29", printed={"sgst": D("207.00")},
        cases=["built_to_fail", "unequal_halves"],
        expected_signals=["LC-43", "LC-45"],
        notes="The SGST is printed wrong, so CGST and SGST are not equal halves."),
]  # fmt: skip
BY_ID = {d.id: d for d in DOCUMENTS}


# -------------------------------------------------------------------
# Keys: the record each document should produce
# -------------------------------------------------------------------
def transcription(doc: Doc) -> list[list[tuple[str, list]]]:
    return [page_markdown(blocks) for blocks in page_blocks(doc)]


def transcription_markdown(doc: Doc) -> str:
    parts = []
    for n, lines in enumerate(transcription(doc), start=1):
        parts.append(f"<!-- page {n} -->\n" + "\n".join(text for text, _ in lines))
    return "\n\n".join(parts) + "\n"


def _num(value) -> str | None:
    return None if value is None else f"{value}"


def build_key(doc: Doc) -> dict:
    """The answer key, in the stored record's JSON (InvoiceRecord)."""
    pages = transcription(doc)
    parties = {
        "vendor": dict.fromkeys(("name", "gstin", "address", "state")),
        "buyer": dict.fromkeys(("name", "gstin", "address", "state")),
    }
    details = dict.fromkeys(
        ("invoice_number", "invoice_date", "due_date", "place_of_supply", "currency")
    )
    totals = dict.fromkeys(
        ("subtotal", "cgst", "sgst", "igst", "cess", "round_off", "total")
    )
    lines: list[dict] = []
    for page_no, page in enumerate(pages, start=1):
        for line_no, (text, items) in enumerate(page, start=1):
            cite = {"page": page_no, "first_line": line_no, "last_line": line_no,
                    "quote": text}  # fmt: skip
            for item in items:
                if isinstance(item, LineValue):
                    lines.append((item, {
                        "citation": cite,
                        "description": item.cells["description"],
                        "hsn_sac": item.cells.get("hsn_sac"),
                        "quantity": item.cells["quantity"],
                        "unit_price": item.cells["unit_price"],
                        "tax_rate": item.cells.get("tax_rate"),
                        "amount": item.cells["amount"],
                    }))  # fmt: skip
                    continue
                holder, name = item.path.split(".")
                if holder == "totals":
                    totals[name] = {
                        "citation": cite,
                        "text": item.text,
                        "rate": item.rate,
                    }
                else:
                    target = details if holder == "details" else parties[holder]
                    target[name] = {"citation": cite, "text": item.text}
    a = doc.amounts()

    def party(role: str, p: Party | None) -> dict:
        printed = parties[role]
        gstin = p.gstin if printed["gstin"] else None
        code = gstin[:2] if gstin else (p.state_code if printed["state"] else None)
        return {"printed": printed, "derived": {"gstin": gstin, "state_code": code}}

    record = {
        "schema_version": 1,
        "domain": "finance",
        "document": {
            "document_id": doc.id,
            "type": doc.type,
            "has_text_layer": doc.file_format == "pdf",
        },
        "vendor": party("vendor", doc.vendor),
        "buyer": party("buyer", doc.buyer),
        "details": {
            "printed": details,
            "derived": {
                "invoice_date": doc.on.isoformat(),
                "due_date": doc.due.isoformat() if doc.due else None,
                "place_of_supply_code": doc.place_code,
            },
        },
        "totals": {
            "printed": totals,
            "derived": {
                **{
                    k: _num(a[k]) if totals[k] is not None else None
                    for k in ("subtotal", "cgst", "sgst", "igst", "round_off", "total")
                },
                "cess": None,
                **{f"{k}_rate": _num(a[f"{k}_rate"]) for k in ("cgst", "sgst", "igst")},
            },
        },
        "line_items": [
            {
                "id": f"line-{n}",
                "printed": printed,
                "derived": {
                    "quantity": _num(item.item.quantity),
                    "unit_price": _num(item.item.unit_price),
                    "tax_rate": _num(item.item.rate if printed["tax_rate"] else None),
                    "amount": _num(item.item.printed_amount),
                },
            }
            for n, (item, printed) in enumerate(lines, start=1)
        ],
        "pages": [
            {"page": n, "lines": [text for text, _ in page], "text_layer": None}
            for n, page in enumerate(pages, start=1)
        ],
    }
    return record


# -------------------------------------------------------------------
# Files
# -------------------------------------------------------------------
def render(doc: Doc) -> bytes:
    pdf = pdf_bytes(_Printable(doc))
    if doc.file_format == "pdf":
        return pdf
    if doc.file_format == "scan_pdf":
        return scanned_pdf(pdf)
    return page_images(pdf, "png")[0]


@dataclass
class _Printable:
    """What dataset.render needs of a document."""

    doc: Doc

    @property
    def id(self):
        return self.doc.id

    @property
    def paper(self):
        return self.doc.paper

    def page_blocks(self):
        return page_blocks(self.doc)


def manifest() -> dict:
    return {
        "name": "intellidocs synthetic invoices v1",
        "description": "Fictional businesses, tax invoices and receipts for the "
        "invoice pack and its checks. See README.md.",
        "domain": "finance",
        "folders": FOLDERS,
        "documents": [
            {
                "id": d.id,
                "folder": d.folder,
                "type": d.type,
                "file": f"documents/{d.file_name}",
                "content_type": CONTENT_TYPES[d.file_format],
                "pages": len(page_blocks(d)),
                "has_text_layer": d.file_format == "pdf",
                "invoice_date": d.on.isoformat(),
                "key": f"keys/{d.id}.json",
                "transcription": f"transcriptions/{d.id}.md",
                "cases": d.cases,
                "notes": d.notes,
                "split": d.split,
                "expected_end_state": "needs_review"
                if d.expected_signals
                else "checks_passed",
                "expected_signals": d.expected_signals,
            }
            for d in DOCUMENTS
        ],
    }


def readme(data: dict) -> str:
    names = {f["key"]: f["name"] for f in data["folders"]}
    rows = "\n".join(
        f"| {d['id']} | {names[d['folder']]} | {d['type']} | `{d['file'].split('/')[-1]}` | "
        f"{d['pages']} | {d['split']} | {', '.join(d['expected_signals']) or 'checks_passed'} | "
        f"{d['notes']} |"
        for d in data["documents"]
    )
    return f"""# Synthetic invoices (v1)

Generated by `scripts/src/dataset/invoices.py` (`python -m dataset.invoices` from
`scripts/src`); do not edit these files by hand. Every business, GSTIN and
amount is made up, and every page says so in its footer.

{len(data["documents"])} documents in {len(data["folders"])} folders. Each has the uploaded file
(`documents/`), an answer key in the stored record format (`keys/`, schema
`scripts/schemas/invoice_record.v1.json`) and its expected transcription
(`transcriptions/`). The keys' derived values (amounts, dates, state codes)
are worked out by the generator from the quantities, prices and rates, apart
from the pack's code. `expected_signals` are the routing signals a document is
built to raise; `split` is `dev` for the documents used while writing the
prompts and checks, `test` for the rest. The models' recorded replies for these
documents are in `../cassettes/`, so `python -m evals.run --pack finance --replay`
scores them with no model.

| ID | Folder | Type | File | Pages | Split | Expected | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
{rows}
"""


def _json(data) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()


def outputs() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for doc in DOCUMENTS:
        files[f"documents/{doc.file_name}"] = render(doc)
        files[f"keys/{doc.id}.json"] = _json(build_key(doc))
        files[f"transcriptions/{doc.id}.md"] = transcription_markdown(doc).encode()
    data = manifest()
    files["manifest.json"] = _json(data)
    files["README.md"] = readme(data).encode()
    return files


def write(target: Path = DATASET_DIR) -> list[Path]:
    files = outputs()
    for sub in ("documents", "keys", "transcriptions"):
        folder = target / sub
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            if f"{sub}/{old.name}" not in files:
                old.unlink()
    written = []
    for rel, data in files.items():
        path = target / rel
        path.write_bytes(data)
        written.append(path)
    return written


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DATASET_DIR
    for path in write(target):
        print(f"wrote {path}")


if __name__ == "__main__":
    main()
