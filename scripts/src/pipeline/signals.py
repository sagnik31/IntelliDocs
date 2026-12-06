"""
What makes an item or a document low confidence: the one list of signals,
each with an id, what kind it is, and the reason a reviewer reads.

    routing       deterministic; any hit sends the document to needs_review
    info          shown in review, never routes
    operational   how the run went (fallback model, repairs); logged and
                  stored, never routes
    model_judged  planned (a judge score, two models disagreeing); recorded
                  only until evals have calibrated them, never routes

There is one table for every pack, so a signal's id names one reason
everywhere. Which hits a run raises, and how a record is marked with
them, is each pack's (its collect_signals and apply_signals:
domains/medical/signals.py, domains/invoices/signals.py). A hit's level
follows what it is on: an item id is a field-level hit on that item, a
part of the record (for the medical pack, "patient", the printed patient
details) one on that part, and "document" or no item one on the document
as a whole.

Reasons are stored on an item's provenance as "LC-nn: <reason>" (with the
field after the id when there is one, "LC-nn [value_text]: ..."), so they
stay plain strings in the record schema and the id can be read back.

Errors from the validators reach this list only after repair and the
fallback model: by the time the graph collects signals, an error finding
is one that every parse attempt left in place.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum

from pydantic import Field

from record.common import ItemStatus, Provenance, Strict

UNREADABLE = "[unreadable]"


class Kind(str, Enum):
    ROUTING = "routing"
    INFO = "info"
    OPERATIONAL = "operational"
    MODEL_JUDGED = "model_judged"


@dataclass(frozen=True)
class Signal:
    id: str
    kind: Kind
    reason: str  # what the reviewer reads

    @property
    def routes(self) -> bool:
        return self.kind is Kind.ROUTING


def _signals(*rows: tuple[str, Kind, str]) -> dict[str, Signal]:
    return {id: Signal(id, kind, reason) for id, kind, reason in rows}


R, INFO, OP, MJ = Kind.ROUTING, Kind.INFO, Kind.OPERATIONAL, Kind.MODEL_JUDGED
SIGNALS = _signals(
    ("LC-01", R, "The page marks this text as unreadable."),
    ("LC-02", R, "A page was not fully transcribed; content may be missing."),
    ("LC-03", R, "The value differs from the PDF's own text."),
    ("LC-04", R, "The value is not on the line it cites."),
    ("LC-05", R, "This medicine is not on a line that holds a medicine."),
    ("LC-06", R, "A medicine line has no entry in the record."),
    ("LC-07", R, "The remark is not printed by the test or panel it is on."),
    ("LC-08", R, "The document could not be parsed into a record."),
    ("LC-09", R, "Units or reference ranges are inconsistent."),
    ("LC-10", R, "The printed flag differs from the flag computed from the range."),
    ("LC-11", R, "A date is impossible, or out of order."),
    ("LC-12", R, "The document is undated."),
    ("LC-13", R, "The printed patient does not match the patient uploaded to."),
    ("LC-14", R, "Document type not supported; not parsed."),
    ("LC-15", R, "The model's document type and the keyword check disagree."),
    ("LC-16", R, "The value may have been read from its own reference range."),
    ("LC-17", R, "A row of a results table has no result in the record."),
    ("LC-18", R, "A model's input may have been cut short; content may be missing."),
    ("LC-19", R, "This item is in the record twice, read from the same lines."),
    ("LC-20", R, "Pages of the document print different patient details or dates."),
    ("LC-21", R, "The page prints the end-of-page marker; its reading may stop early."),
    (
        "LC-22",
        R,
        "No patient name, ID or date of birth was read; the patient is not confirmed.",
    ),
    (
        "LC-23",
        R,
        "A printed part is in the wrong field: a strength in the name, a frequency"
        " as the dose, a flag in the value, a unit left out, or an allergy without its"
        " own parts.",
    ),
    ("LC-24", R, "The result is read from a table's header, not a row of results."),
    # The invoice pack's own signals (docs/adr/0018-domain-packs.md): one
    # table for every pack, so a signal's id names one reason everywhere.
    ("LC-40", R, "Quantity times unit price is not the line's amount."),
    ("LC-41", R, "The line amounts don't add up to the subtotal."),
    ("LC-42", R, "The subtotal, taxes, cess and round-off don't add up to the total."),
    ("LC-43", R, "A tax amount is not its rate times the taxable amount."),
    ("LC-44", R, "A GSTIN's format or check character is wrong."),
    (
        "LC-45",
        R,
        "The taxes don't fit the supply: CGST and SGST in equal halves within a"
        " state, IGST between states.",
    ),
    ("LC-46", R, "The due date is before the invoice date."),
    ("LC-47", R, "The invoice number, date, vendor, buyer or total was not read."),
    ("LC-48", R, "Another invoice in this folder has the same vendor and number."),
    ("LC-I1", INFO, "No PDF text layer, so the reading has no independent check."),
    ("LC-I2", INFO, "Transcription lines that no extracted item uses."),
    ("LC-I3", INFO, "A range, flag or unit that code could not read."),
    ("OP-1", OP, "The fallback model produced the record."),
    ("OP-2", OP, "The parse was repaired before it passed."),
    ("OP-3", OP, "A model was switched off or back on by the circuit breaker."),
    ("MJ-1", MJ, "A judge model's score for the extraction (not calibrated)."),
    ("MJ-2", MJ, "The two models read the value differently (not calibrated)."),
)


class SignalHit(Strict):
    """One signal raised for one item, field or document in a run."""

    signal: str
    item_id: str | None = None  # an item id, "patient", or None for the document
    field: str | None = None
    finding: int | None = Field(
        default=None, description="Index of the finding behind it, if any."
    )
    details: dict[str, int | str] = {}

    @property
    def routes(self) -> bool:
        return SIGNALS[self.signal].routes

    @property
    def reason(self) -> str:
        where = f" [{self.field}]" if self.field and self.item_id else ""
        return f"{self.signal}{where}: {SIGNALS[self.signal].reason}"


def needs_review(hits: list[SignalHit]) -> bool:
    return any(h.routes for h in hits)


# -------------------------------------------------------------------
# What every pack's signal collection shares (each pack's signals.py)
# -------------------------------------------------------------------
def page_hits(
    *,
    capped_pages: Iterable[int] = (),
    empty_pages: Iterable[int] = (),
    truncated_pages: Iterable[int] = (),
    parse_truncated: bool = False,
    marker_pages: Iterable[int] = (),
) -> list[SignalHit]:
    """
    The hits on how fully the pages were read, in this order: LC-02 for a
    page whose transcription hit the token cap, then for one with no line
    read (an empty reply is never taken as a page read in full); LC-18 for
    a page's transcription prompt, then the parse's, that may have been cut
    to fit the context window; LC-21 for a page whose reading may have
    stopped at the printed end marker.
    """
    hits = [SignalHit(signal="LC-02", details={"page": p}) for p in capped_pages]
    hits += [
        SignalHit(signal="LC-02", details={"page": p, "reason": "no lines read"})
        for p in empty_pages
    ]
    hits += [SignalHit(signal="LC-18", details={"page": p}) for p in truncated_pages]
    if parse_truncated:
        hits.append(SignalHit(signal="LC-18", details={"step": "parse"}))
    hits += [SignalHit(signal="LC-21", details={"page": p}) for p in marker_pages]
    return hits


def finding_hits(
    findings: Sequence,
    signal_of: Callable[[object], str | None],
    document_level: set[str],
) -> list[SignalHit]:
    """
    One hit for each finding that raises a signal (`signal_of`, the pack's
    rule), naming the finding by its index. A signal in `document_level`,
    and a finding on the document, go on the document; any other goes on
    the finding's item.
    """
    hits = []
    for n, f in enumerate(findings):
        signal = signal_of(f)
        if signal is None:
            continue
        item = (
            None if signal in document_level or f.item_id == "document" else f.item_id
        )
        hits.append(SignalHit(signal=signal, item_id=item, field=f.field, finding=n))
    return hits


def run_hits(
    *,
    classify_disagree: bool = False,
    text_layer: bool | None = None,
    parsed: bool = False,
    record_model_role: str | None = None,
    repairs: int = 0,
    breaker_switches: Iterable[dict] = (),
) -> list[SignalHit]:
    """
    The hits on how the run went, in this order: LC-15 when the model's
    type and the keyword check disagreed; LC-I1 for a record (`text_layer`
    not None) whose file has no text layer; OP-1 for a parsed record the
    fallback model produced; OP-2 with the number of repairs; one OP-3 for
    each circuit breaker switch ({event, model, model_role}).
    """
    hits: list[SignalHit] = []
    if classify_disagree:
        hits.append(SignalHit(signal="LC-15"))
    if text_layer is False:
        hits.append(SignalHit(signal="LC-I1"))
    if parsed and record_model_role == "fallback":
        hits.append(SignalHit(signal="OP-1"))
    if repairs:
        hits.append(SignalHit(signal="OP-2", details={"repairs": repairs}))
    hits += [SignalHit(signal="OP-3", details=dict(s)) for s in breaker_switches]
    return hits


def mark(holders: dict[str | None, Provenance | None], hits: list[SignalHit]) -> None:
    """
    Mark each holder's provenance from the routing hits: a holder with a hit
    is low confidence with its reasons, in the order they came, every other
    one validated. `holders` maps an item id (None for the document) to its
    provenance; a hit on an id no holder has goes on the document. Info,
    operational and model-judged hits mark nothing. Every holder must
    already have a provenance (observability.stamp).
    """
    if any(p is None for p in holders.values()):
        raise ValueError("stamp the record's provenance before applying signals")
    reasons: dict[str | None, list[str]] = {}
    for h in hits:
        if not h.routes:
            continue
        key = h.item_id if h.item_id in holders else None
        reasons.setdefault(key, [])
        if h.reason not in reasons[key]:
            reasons[key].append(h.reason)
    for key, provenance in holders.items():
        if key in reasons:
            provenance.low_confidence_reasons = reasons[key]
            provenance.status = ItemStatus.LOW_CONFIDENCE
        else:
            provenance.low_confidence_reasons = []
            provenance.status = ItemStatus.VALIDATED
