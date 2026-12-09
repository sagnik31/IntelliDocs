"""
The spend view: every finance document of an organisation, totalled by
month, by vendor or by tax head, by code alone (no model). The finance
pack offers it to the core as one of its organisation views
(`org_views`), which `POST /internal/org-view` serves. See
docs/finance.md#spend.

Rules:
- It reads every live finance document of the organisation whose run
  ended (checks_passed, needs_review, verified), as reviewers left it. A
  failed document, one still processing, one whose domain is undecided or
  another pack's, and one of the type no pack reads, is never counted. A
  file uploaded twice counts once (the summary's copy rule).
- Every amount is the one code derived from a printed amount
  (domains/finance/derive.py), cited to its page and lines. An amount not
  read as a number is never guessed: the invoice is counted as having
  none, apart.
- Different currencies are never added together: each row is one group in
  one currency.
- A document awaiting review is counted and marked. Of a pair the
  duplicate check flagged (LC-48: same vendor, same number), the earlier
  upload is counted and each later one is left out of the totals and
  listed as left out, with the document it repeats.
- By month: the invoice date's month; an undated invoice is counted apart
  and left out of every row. A date range keeps the invoices dated within
  it (both ends included), so an undated invoice is left out of it.
- By vendor: the vendor's folder (the app-made one filing chose, or the
  one a person moved it to); a document filed in no vendor's folder is
  grouped as not filed.
- By tax head: CGST, SGST, IGST and cess, each the sum of the derived tax
  amounts; "Untaxed" is the totals of invoices that print no tax amount.
- Each row lists the documents it adds, each with its cited amount, and
  the sum, as a decimal string to the paisa.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from domains.finance.derive import currency_code
from domains.finance.record import InvoiceRecord, InvoiceType
from domains.finance.review import reviewed_view
from domains.finance.validators import _key, peer_of, same_vendor
from record.review import signal_ids

FINISHED = ("checks_passed", "needs_review", "verified")
DUPLICATE_SIGNAL = "LC-48"
GROUPS = ("month", "vendor", "tax")
TAX_HEADS = (("cgst", "CGST"), ("sgst", "SGST"), ("igst", "IGST"), ("cess", "Cess"))
UNTAXED = ("untaxed", "Untaxed")
NOT_FILED = "Not filed in a vendor's folder"


@dataclass(frozen=True)
class SpendInput:
    """One finance document of the organisation, as the view reads it."""

    document_id: str
    name: str  # the uploaded file's name
    uploaded_at: datetime
    status: str | None  # insights.status
    folder_id: str | None  # its vendor's folder, if filed in one
    folder_name: str | None
    record: InvoiceRecord | None  # the reviewed view


def _amount(record: InvoiceRecord, which: str):
    """(value, citation) of one derived amount, or None when not read."""
    totals = record.totals
    if totals is None:
        return None
    printed = getattr(totals.printed, which)
    value = getattr(totals.derived, which)
    if printed is None or value is None:
        return None
    return value, printed.citation


def _flagged_duplicate(record: InvoiceRecord) -> bool:
    p = record.document.provenance
    return p is not None and DUPLICATE_SIGNAL in signal_ids(p.low_confidence_reasons)


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _in_range(on: date | None, start: date | None, end: date | None) -> bool:
    if start is None and end is None:
        return True
    if on is None:
        return False
    return (start is None or on >= start) and (end is None or on <= end)


def spend(
    inputs: list[SpendInput],
    *,
    group: str = "month",
    start: date | None = None,
    end: date | None = None,
) -> dict:
    """The view's answer: its rows in one grouping, and what it left out."""
    if group not in GROUPS:
        raise ValueError(f"unknown grouping {group!r}")
    usable = [
        i
        for i in inputs
        if i.status in FINISHED
        and i.record is not None
        and i.record.document.type is not InvoiceType.OTHER
    ]
    usable.sort(key=lambda i: (i.uploaded_at, i.document_id))

    counted: list[SpendInput] = []
    left_out: list[dict] = []
    no_total = undated = 0
    for item in usable:
        record = item.record
        details = record.details
        on = details.derived.invoice_date if details else None
        if not _in_range(on, start, end):
            continue
        if _flagged_duplicate(record):
            me = peer_of(record)
            earlier = next(
                (
                    c
                    for c in counted
                    if _key(me.invoice_number) is not None
                    and _key(peer_of(c.record).invoice_number)
                    == _key(me.invoice_number)
                    and same_vendor(
                        me.vendor_gstin,
                        me.vendor_name,
                        peer_of(c.record).vendor_gstin,
                        peer_of(c.record).vendor_name,
                    )
                ),
                None,
            )
            if earlier is not None:
                left_out.append(
                    {
                        "document_id": item.document_id,
                        "name": item.name,
                        "reason": "duplicate",
                        "duplicate_of": earlier.document_id,
                    }
                )
                continue
        counted.append(item)
        if _amount(record, "total") is None:
            no_total += 1
        if on is None:
            undated += 1

    rows: dict[tuple, dict] = {}

    def add(key, label, item, found):
        value, citation = found
        currency = currency_code(
            item.record.details.printed.currency.text
            if item.record.details and item.record.details.printed.currency
            else None
        )
        row = rows.setdefault(
            (key, currency),
            {
                "key": key,
                "label": label,
                "currency": currency,
                "sum": Decimal("0"),
                "documents": [],
            },
        )
        row["sum"] += value
        row["documents"].append(
            {
                "document_id": item.document_id,
                "name": item.name,
                "amount": _money(value),
                "page": citation.page,
                "first_line": citation.first_line,
                "last_line": citation.last_line,
                "needs_review": item.status == "needs_review",
            }
        )

    for item in counted:
        record = item.record
        total = _amount(record, "total")
        if group == "month":
            on = record.details.derived.invoice_date if record.details else None
            if total is not None and on is not None:
                add(f"{on:%Y-%m}", f"{on:%B %Y}", item, total)
        elif group == "vendor":
            if total is not None:
                if item.folder_id:
                    add(item.folder_id, item.folder_name or "", item, total)
                else:
                    add("", NOT_FILED, item, total)
        else:
            taxes = [(k, label, _amount(record, k)) for k, label in TAX_HEADS]
            taxed = [(k, label, a) for k, label, a in taxes if a is not None]
            for k, label, a in taxed:
                add(k, label, item, a)
            if not taxed and total is not None:
                add(UNTAXED[0], UNTAXED[1], item, total)

    order = {k: n for n, (k, _) in enumerate((*TAX_HEADS, UNTAXED))}

    def sort_key(row):
        if group == "month":
            return (row["key"], row["currency"])
        if group == "vendor":
            return (row["currency"], -row["sum"], row["label"].casefold(), row["key"])
        return (order[row["key"]], row["currency"])

    out = []
    for row in sorted(rows.values(), key=sort_key):
        out.append(
            {
                **row,
                "sum": _money(row["sum"]),
                "count": len(row["documents"]),
                "needs_review": sum(d["needs_review"] for d in row["documents"]),
            }
        )
    return {
        "group": group,
        "from": start.isoformat() if start else None,
        "to": end.isoformat() if end else None,
        "rows": out,
        "counted": len(counted),
        "needs_review": sum(i.status == "needs_review" for i in counted),
        "no_total": no_total,
        "undated": undated if group == "month" else 0,
        "left_out": left_out,
        "currencies": sorted({r["currency"] for r in out}),
    }


# A file uploaded twice counts once: of the same SHA-256, a verified copy
# first, then a finished one, then the earliest (the summary's rule, less
# its preference for a corrected copy, which the view doesn't need).
_LOAD_SQL = """
SELECT id, original_name, uploaded_at, status, folder_id, folder_name, record
FROM (
    SELECT d.id::text AS id, d.original_name, d.uploaded_at, i.status,
           f.id::text AS folder_id, f.name AS folder_name, r.record,
           row_number() OVER (
               PARTITION BY coalesce(d.sha256, d.id::text)
               ORDER BY CASE i.status
                            WHEN 'verified' THEN 0
                            WHEN 'checks_passed' THEN 1
                            WHEN 'needs_review' THEN 1
                            ELSE 2
                        END,
                        d.uploaded_at, d.id
           ) AS copy
    FROM documents d
    LEFT JOIN insights i ON i.document_id = d.id
    LEFT JOIN document_records r ON r.document_id = d.id
    LEFT JOIN folders f ON f.id = d.folder_id AND f.kind = 'entity'
        AND f.domain = 'finance' AND f.deleted_at IS NULL
    WHERE d.org_id = %s AND d.domain = 'finance' AND d.deleted_at IS NULL
) live
WHERE copy = 1
ORDER BY uploaded_at, id
"""


def load_inputs(conn, org_id: str) -> list[SpendInput]:
    """Every live finance document of the organisation, as the view reads it."""
    with conn.cursor() as cur:
        cur.execute(_LOAD_SQL, (org_id,))
        rows = cur.fetchall()
    return [
        SpendInput(
            document_id=doc_id,
            name=name,
            uploaded_at=uploaded_at,
            status=status,
            folder_id=folder_id,
            folder_name=folder_name,
            record=reviewed_view(InvoiceRecord.model_validate(record))
            if record is not None and status in FINISHED
            else None,
        )
        for doc_id, name, uploaded_at, status, folder_id, folder_name, record in rows
    ]


def _date(text) -> date | None:
    if text in (None, ""):
        return None
    return date.fromisoformat(str(text))


def spend_view(conn, org_id: str, params: dict) -> dict:
    """The organisation view `spend`: params {group, from, to}."""
    return spend(
        load_inputs(conn, org_id),
        group=params.get("group") or "month",
        start=_date(params.get("from")),
        end=_date(params.get("to")),
    )


ORG_VIEWS = {"spend": spend_view}
