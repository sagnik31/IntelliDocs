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
everywhere: the core lists the signals it raises itself, each pack lists
its own (its signal_rows), and SIGNALS holds them all. Which hits a run
raises, and how a record is marked with them, is each pack's (its
collect_signals and apply_signals). A hit's level follows what it is on:
an item id is a field-level hit on that item, a named part of the record
(such as the printed details of whom the document is about) one on that
part, and "document" or no item one on the document as a whole.

Reasons are stored on an item's provenance as "LC-nn: <reason>" (with the
field after the id when there is one, "LC-nn [value_text]: ..."), so they
stay plain strings in the record schema and the id can be read back.

Errors from the validators reach this list only after repair and the
fallback model: by the time the graph collects signals, an error finding
is one that every parse attempt left in place.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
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


def rows(*rows: tuple[str, Kind, str]) -> tuple[Signal, ...]:
    """Signals from (id, kind, reason) rows, as the core and each pack list them."""
    return tuple(Signal(id, kind, reason) for id, kind, reason in rows)


R, INFO, OP, MJ = Kind.ROUTING, Kind.INFO, Kind.OPERATIONAL, Kind.MODEL_JUDGED
# The signals the core raises itself, or whose wording names no domain. Each
# pack lists its own (`signal_rows`, in its signals.py).
CORE_SIGNALS = rows(
    ("LC-01", R, "The page marks this text as unreadable."),
    ("LC-02", R, "A page was not fully transcribed; content may be missing."),
    ("LC-03", R, "The value differs from the PDF's own text."),
    ("LC-04", R, "The value is not on the line it cites."),
    ("LC-08", R, "The document could not be parsed into a record."),
    ("LC-11", R, "A date is impossible, or out of order."),
    ("LC-12", R, "The document is undated."),
    ("LC-14", R, "Document type not supported; not parsed."),
    ("LC-15", R, "The model's document type and the keyword check disagree."),
    ("LC-18", R, "A model's input may have been cut short; content may be missing."),
    ("LC-19", R, "This item is in the record twice, read from the same lines."),
    ("LC-21", R, "The page prints the end-of-page marker; its reading may stop early."),
    ("LC-30", R, "The domain was chosen by the embedding model; confirm it."),
    ("LC-31", R, "Pages of the document read as different domains; choose its domain."),
    ("LC-32", R, "No name could be read to file the document; choose its folder."),
    ("LC-33", R, "The domain could not be decided; choose it."),
    ("LC-I1", INFO, "No PDF text layer, so the reading has no independent check."),
    ("LC-I2", INFO, "Transcription lines that no extracted item uses."),
    ("OP-1", OP, "The fallback model produced the record."),
    ("OP-2", OP, "The parse was repaired before it passed."),
    ("OP-3", OP, "A model was switched off or back on by the circuit breaker."),
    ("MJ-1", MJ, "A judge model's score for the extraction (not calibrated)."),
    ("MJ-2", MJ, "The two models read the value differently (not calibrated)."),
)

_GROUPS = ("LC-I", "LC-", "OP-", "MJ-")


def _order(signal_id: str) -> tuple[int, str]:
    """The table's order: LC-nn by number, then LC-In, OP-n and MJ-n."""
    group = next(n for n, g in enumerate(_GROUPS) if signal_id.startswith(g))
    group = {0: 1, 1: 0}.get(group, group)  # LC-nn before LC-In
    return group, signal_id.rsplit("-", 1)[1].zfill(4)


class SignalTable(Mapping[str, Signal]):
    """
    The one table of signals: the core's rows and every registered pack's,
    so a signal's id names one reason everywhere. Built on first use, since
    the packs import this module; a duplicate id is an error.
    """

    def __init__(self, core: tuple[Signal, ...]):
        self._core = core
        self._table: dict[str, Signal] | None = None

    def _rows(self) -> dict[str, Signal]:
        if self._table is None:
            import domains

            table: dict[str, Signal] = {}
            sources = [("core", self._core)] + [
                (name, pack.signal_rows) for name, pack in domains.packs().items()
            ]
            for source, signals in sources:
                for s in signals:
                    if s.id in table:
                        raise ValueError(f"signal {s.id} is listed twice ({source})")
                    table[s.id] = s
            self._table = {k: table[k] for k in sorted(table, key=_order)}
        return self._table

    def __getitem__(self, signal_id: str) -> Signal:
        return self._rows()[signal_id]

    def __iter__(self):
        return iter(self._rows())

    def __len__(self) -> int:
        return len(self._rows())


SIGNALS = SignalTable(CORE_SIGNALS)


class SignalHit(Strict):
    """One signal raised for one item, field or document in a run."""

    signal: str
    item_id: str | None = (
        None  # an item id, a header part's id, or None for the document
    )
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


def route_hits(route) -> list[SignalHit]:
    """
    The hits on how the document's domain was decided (pipeline/route.py),
    raised for every pack alike: LC-31 for pages read as different domains,
    LC-33 for a domain no step could decide, LC-30 for one the embedding
    model chose, which a person confirms. None for a domain decided by rule
    or by a person, or a state with no route.
    See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """
    if route is None:
        return []
    if route.outcome == "mixed":
        return [SignalHit(signal="LC-31")]
    if route.outcome == "undecided":
        return [SignalHit(signal="LC-33")]
    if route.decided_by == "model":
        return [SignalHit(signal="LC-30")]
    return []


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
