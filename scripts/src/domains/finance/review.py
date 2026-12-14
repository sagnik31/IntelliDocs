"""
A person's review of an invoice's stored record: confirming a part's
reading or correcting one of its printed values, by the same rules as the
medical pack's review (domains/medical/record/review.py). See
docs/adr/0011-clinician-review.md.

What can be reviewed: the vendor and the buyer (name, GSTIN, address,
state), the invoice's details (number, date, due date, place of supply,
currency), each line item's printed parts (description, HSN/SAC,
quantity, unit price, tax rate, amount) and the totals (subtotal, CGST,
SGST, IGST, cess, round-off and total, and a tax's printed rate as
`cgst.rate`). The document as a whole can be confirmed, never corrected.

Rules, as the medical pack's:
- The model's reading is never overwritten: a correction is appended to
  the part's `corrections`, and `printed` stays as read.
- `reviewed_view` applies each part's corrections and works its derived
  values out again by the code that built them (build.py): a corrected
  amount is read as a number again, a corrected GSTIN gives its state code.
- A value that was printed as a text with a source (a party's or the
  details' field, an amount of the totals) and was not read can't be
  filled in, since there is no place it was read from. The one exception
  is the invoice's date when none was read: a reviewer adds it from the
  source, as an undated medical document can be dated; it is kept as a
  correction with no original, and the view derives the date from it. A
  line's plain parts (HSN/SAC, quantity, unit price, tax rate) and a
  tax's rate may be entered when not read, as a medical item's plain
  fields may.
- A corrected value goes through the checks that apply to the values on
  their own: the arithmetic (each line, the subtotal, the total, each
  tax), the GSTINs, the supply rule, the dates and the required values.
  Never the checks against the transcription (the reviewer read the
  source) nor the folder's duplicate check, which needs the folder's
  other invoices. What they find on the part, and anything they find that
  they did not before the correction, is returned for the reviewer to
  see; it never refuses the value.
- LC-48 (another invoice in the folder has the same vendor and number) is
  acknowledged by name: confirming the document alone doesn't answer it.
"""

import re
from datetime import date

from domains.finance import build
from domains.finance.derive import parse_date
from domains.finance.record import InvoiceRecord, PrintedAmount
from domains.finance.validators import (
    check_dates,
    check_gstins,
    check_grand_total,
    check_line_totals,
    check_required,
    check_subtotal,
    check_supply,
    check_tax_amounts,
)
from record.common import Correction, ItemStatus, PrintedText, Provenance
from record.review import (
    ReviewAction,
    ReviewError,
    ReviewRequest,
    ReviewResult,
    check_acknowledged,
    checked_note,
    checked_value,
    latest_correction,
    signal_ids,
)

DOCUMENT = "document"
PARTIES = ("vendor", "buyer")
DATE_FIELD = "invoice_date"
ACKNOWLEDGED_BY_NAME = ("LC-48",)
NOT_CORRECTABLE = {"citation"}

# "total" or "cgst.rate"
_PATH = re.compile(r"^([a-z_]+)(?:\.(rate))?$")


def flagged(record: InvoiceRecord) -> int:
    """How many parts are still low confidence (awaiting review)."""
    return sum(
        1
        for _, h in record.holders()
        if h.provenance is not None and h.provenance.status is ItemStatus.LOW_CONFIDENCE
    )


def _holder(record: InvoiceRecord, item_id: str):
    for hid, holder in record.holders():
        if hid == item_id:
            return holder
    raise ReviewError(f"the record has no item {item_id!r}")


# -------------------------------------------------------------------
# Reading and writing one printed value
# -------------------------------------------------------------------
def _split(path: str | None) -> tuple[str, bool]:
    m = _PATH.match(path or "")
    if not m:
        raise ReviewError(f"{path!r} is not a field")
    return m[1], m[2] is not None


def _sourced(printed, name: str) -> bool:
    """Whether the field is a printed text with its own source."""
    info = type(printed).model_fields.get(name)
    note = str(info.annotation) if info is not None else ""
    return "PrintedText" in note or "PrintedAmount" in note


def read_field(printed, path: str) -> str | None:
    """
    The text of one printed value: a party's or the details' field, an
    amount of the totals or its rate (`cgst.rate`), or a line's part.
    Raises ReviewError for a field that isn't a reading or doesn't exist,
    and for a sourced value that was not read.
    """
    name, rate = _split(path)
    if name in NOT_CORRECTABLE or name not in type(printed).model_fields:
        raise ReviewError(f"{path!r} can't be corrected")
    value = getattr(printed, name)
    if rate:
        if not isinstance(value, PrintedAmount):
            raise ReviewError(
                f"nothing was read for {name!r}, so its rate can't be corrected"
            )
        return value.rate
    if isinstance(value, (PrintedText, PrintedAmount)):
        return value.text
    if value is None:
        if _sourced(printed, name):
            raise ReviewError(
                f"nothing was read for {path!r}, so it can't be corrected"
            )
        return None
    if not isinstance(value, str):
        raise ReviewError(f"{path!r} can't be corrected")
    return value


def _write_field(printed, path: str, text: str):
    """A copy of the printed value with one field's text replaced."""
    name, rate = _split(path)
    value = getattr(printed, name)
    if rate:
        value = value.model_copy(update={"rate": text})
    elif isinstance(value, (PrintedText, PrintedAmount)):
        value = value.model_copy(update={"text": text})
    else:
        value = text
    return printed.model_copy(update={name: value})


# -------------------------------------------------------------------
# The record as reviewed
# -------------------------------------------------------------------
def _added(printed, c: Correction) -> bool:
    """A date a reviewer entered where none was printed."""
    return c.field == DATE_FIELD and getattr(printed, DATE_FIELD, False) is None


def _corrected(printed, corrections: list[Correction]):
    for c in corrections:  # in order, so the latest of a field wins
        if not _added(printed, c):
            printed = _write_field(printed, c.field, c.corrected)
    return printed


def _entered_date(printed, corrections: list[Correction]) -> str | None:
    added = [c.corrected for c in corrections if _added(printed, c)]
    return added[-1] if added else None


def reviewed_view(record: InvoiceRecord) -> InvoiceRecord:
    """
    The record with every correction applied and the derived values of
    each corrected part worked out again. A record without corrections is
    returned as it is.
    """
    if not any(h.corrections for _, h in record.holders()):
        return record
    keep = ("provenance", "corrections")

    def kept(fresh, old, **more):
        return fresh.model_copy(update={**{k: getattr(old, k) for k in keep}, **more})

    update: dict = {}
    for name in PARTIES:
        part = getattr(record, name)
        if part is not None and part.corrections:
            update[name] = kept(
                build.party(_corrected(part.printed, part.corrections)), part
            )
    d = record.details
    if d is not None and d.corrections:
        update["details"] = kept(
            build.details(
                _corrected(d.printed, d.corrections),
                added_date=_entered_date(d.printed, d.corrections),
            ),
            d,
        )
    t = record.totals
    if t is not None and t.corrections:
        update["totals"] = kept(build.totals(_corrected(t.printed, t.corrections)), t)
    update["line_items"] = [
        kept(build.line_item(0, _corrected(i.printed, i.corrections)), i, id=i.id)
        if i.corrections
        else i
        for i in record.line_items
    ]
    view = record.model_copy(update=update)
    # Validated again as a whole: a correction may not break the record's
    # own rules.
    return InvoiceRecord.model_validate(view.model_dump(mode="json"))


# -------------------------------------------------------------------
# Applying a review
# -------------------------------------------------------------------
def value_checks(view: InvoiceRecord, today: date | None) -> list:
    """The checks that apply to the values on their own (no transcription,
    no folder)."""
    return [
        *check_line_totals(view),
        *check_subtotal(view),
        *check_grand_total(view),
        *check_tax_amounts(view),
        *check_gstins(view),
        *check_supply(view),
        *check_dates(view, today),
        *check_required(view),
    ]


def _key(f) -> tuple:
    return (f.validator, f.item_id, f.field)


def _new_value(holder, request: ReviewRequest, value: str, today: date | None):
    """The model's reading of the corrected field (None for an added date)."""
    if (
        request.item_id == "details"
        and request.field == DATE_FIELD
        and holder.printed.invoice_date is None
    ):
        on = parse_date(value)
        if on is None:
            raise ReviewError(
                f"{DATE_FIELD!r} is not a date that can be read (day first, "
                "four-digit year)"
            )
        if on > (today or date.today()):
            raise ReviewError(f"{DATE_FIELD!r} is in the future")
        return None
    return read_field(holder.printed, request.field)


def apply_review(
    record: InvoiceRecord, request: ReviewRequest, *, today: date | None = None
) -> ReviewResult:
    holder = _holder(record, request.item_id)
    provenance: Provenance | None = holder.provenance
    if provenance is None:
        raise ReviewError(f"{request.item_id!r} has no provenance to review")
    note = checked_note(request)
    signals = signal_ids(provenance.low_confidence_reasons)
    check_acknowledged(request, signals, provenance, ACKNOWLEDGED_BY_NAME)
    update: dict = {}
    original = None

    if request.action is ReviewAction.CONFIRM:
        if request.field is not None or request.value is not None:
            raise ReviewError("a confirmation is of the whole item: no field or value")
        # A corrected part stays corrected: confirming it again confirms
        # the corrected values, and the corrections stand.
        status = (
            ItemStatus.CLINICIAN_CORRECTED
            if provenance.status is ItemStatus.CLINICIAN_CORRECTED
            or latest_correction(holder)
            else ItemStatus.CLINICIAN_CONFIRMED
        )
    else:
        if request.field is None:
            raise ReviewError("a correction names the field it corrects")
        if request.item_id == DOCUMENT:
            raise ReviewError(f"{request.item_id!r} can't be corrected")
        value = checked_value(request)
        original = _new_value(holder, request, value, today)
        current = latest_correction(holder, request.field)
        shown = current.corrected if current is not None else original
        if value == shown:
            raise ReviewError("the value is unchanged: confirm the item instead")
        correction = Correction(
            field=request.field,
            original=original,
            corrected=value,
            clinician=request.reviewer,
            at=request.at,
            note=note,
        )
        update["corrections"] = [*holder.corrections, correction]
        status = ItemStatus.CLINICIAN_CORRECTED

    update["provenance"] = provenance.model_copy(
        update={
            "status": status,
            "prior_review": None,
            "reviewed_by": request.reviewer,
            "reviewed_at": request.at,
        }
    )
    new_record = _replace(record, request.item_id, holder.model_copy(update=update))

    findings = []
    if request.action is ReviewAction.CORRECT:
        before = {_key(f) for f in value_checks(reviewed_view(record), today)}
        findings = [
            f
            for f in value_checks(reviewed_view(new_record), today)
            if f.item_id == request.item_id or _key(f) not in before
        ]
    return ReviewResult(new_record, findings, signals, original, flagged(new_record))


def _replace(record: InvoiceRecord, item_id: str, holder) -> InvoiceRecord:
    if item_id in (DOCUMENT, *PARTIES, "details", "totals"):
        update = {item_id: holder}
    else:
        update = {
            "line_items": [holder if i.id == item_id else i for i in record.line_items]
        }
    new = record.model_copy(update=update)
    return InvoiceRecord.model_validate(new.model_dump(mode="json"))
