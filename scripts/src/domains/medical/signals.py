"""
The medical pack's low-confidence signals: which of the shared signals
(pipeline/signals.py) a lab report's or prescription's run raises, and
the record marked with them. Each validator finding raises its signal
(LC-04 for a value not on its cited line, LC-13 for another patient, and
so on); the rules about the run itself (a page not fully read, a prompt
cut short, parts that print different patient details, an unparsed type,
a classifier disagreement, the fallback model) add theirs. See
docs/adr/0004-deterministic-checks-decide-routing.md.
"""

from domains.medical.record.document import DateSource, DocumentRecord
from domains.medical.record.printed import PARSE_MODELS, DocumentType
from domains.medical.validators import Finding, Severity, Validator
from domains.medical.validators.fields import item_citations
from domains.medical.validators.text import cited_lines, cited_numbers
from pipeline.recheck import ContextChecks
from pipeline.signals import (
    UNREADABLE,
    Kind,
    SignalHit,
    finding_hits,
    mark,
    page_hits,
    rows,
    run_hits,
)
from record.common import Provenance


R, INFO = Kind.ROUTING, Kind.INFO
# The medical pack's own signals, in the one table (pipeline/signals.py).
SIGNALS = rows(
    ("LC-05", R, "This medicine is not on a line that holds a medicine."),
    ("LC-06", R, "A medicine line has no entry in the record."),
    ("LC-07", R, "The remark is not printed by the test or panel it is on."),
    ("LC-09", R, "Units or reference ranges are inconsistent."),
    ("LC-10", R, "The printed flag differs from the flag computed from the range."),
    ("LC-13", R, "The printed patient does not match the patient uploaded to."),
    ("LC-16", R, "The value may have been read from its own reference range."),
    ("LC-17", R, "A row of a results table has no result in the record."),
    ("LC-20", R, "Pages of the document print different patient details or dates."),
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
    ("LC-I3", INFO, "A range, flag or unit that code could not read."),
)

# The signal of each kind of finding. Medicine coverage depends on whether
# the finding is on an item (a medicine with no medicine line) or not (a
# medicine line with no entry); see finding_signal.
_BY_FINDING = {
    (Validator.SOURCE_TEXT, Severity.ERROR): "LC-04",
    (Validator.TEXT_LAYER, Severity.FLAG): "LC-03",
    (Validator.UNITS_RANGES, Severity.FLAG): "LC-09",
    (Validator.UNITS_RANGES, Severity.INFO): "LC-I3",
    (Validator.RANGE_BOUND, Severity.FLAG): "LC-16",
    (Validator.FLAG_AGREEMENT, Severity.FLAG): "LC-10",
    (Validator.FLAG_AGREEMENT, Severity.INFO): "LC-I3",
    (Validator.REMARK_PLACEMENT, Severity.ERROR): "LC-07",
    (Validator.RESULT_COVERAGE, Severity.ERROR): "LC-17",
    (Validator.DATES, Severity.FLAG): "LC-11",
    (Validator.COVERAGE, Severity.INFO): "LC-I2",
    (Validator.PATIENT_MATCH, Severity.FLAG): "LC-13",
    (Validator.DUPLICATES, Severity.ERROR): "LC-19",
    (Validator.FIELD_PLACEMENT, Severity.ERROR): "LC-23",
    (Validator.HEADER_ROW, Severity.ERROR): "LC-24",
}

# Hits on the document as a whole, whatever item the finding names.
_DOCUMENT_LEVEL = {"LC-06", "LC-13", "LC-17", "LC-22"}


def finding_signal(finding: Finding) -> str | None:
    """The signal a finding raises, or None for one that raises none."""
    if (
        finding.validator is Validator.PATIENT_MATCH
        and finding.severity is Severity.FLAG
        and finding.field is None
    ):
        return "LC-22"  # nothing naming the patient was read, so no match
    if finding.validator is Validator.MEDICINE_COVERAGE:
        if finding.severity is not Severity.ERROR:
            return None
        return "LC-05" if finding.item_id else "LC-06"
    return _BY_FINDING.get((finding.validator, finding.severity))


def from_findings(findings: list[Finding]) -> list[SignalHit]:
    return finding_hits(findings, finding_signal, _DOCUMENT_LEVEL)


def unreadable(record: DocumentRecord) -> list[SignalHit]:
    """
    LC-01: an item, or a header value, cites a line marked unreadable. A
    marked line that nothing cites raises LC-01 on the document, with its
    page and line: what couldn't be read may be a value the record lacks.
    """
    hits = []
    cited: set[tuple[int, int]] = set()
    for item_id, field, citation in item_citations(record):
        lines = cited_lines(record, citation) or []
        cited.update((citation.page, n) for n in cited_numbers(record, citation))
        if any(UNREADABLE in line for line in lines):
            item = None if item_id == "document" else item_id
            hits.append(SignalHit(signal="LC-01", item_id=item, field=field))
    for page in record.pages:
        for n, line in enumerate(page.lines, start=1):
            if UNREADABLE in line and (page.page, n) not in cited:
                details = {"page": page.page, "line": n}
                hits.append(SignalHit(signal="LC-01", details=details))
    return hits


def collect(
    *,
    doc_type: DocumentType | None,
    record: DocumentRecord | None,
    parsed: bool,
    findings: list[Finding],
    capped_pages: list[int] = (),
    empty_pages: list[int] = (),
    truncated_pages: list[int] = (),
    marker_pages: list[int] = (),
    parse_truncated: bool = False,
    header_conflicts: list[dict] = (),
    classify_disagree: bool = False,
    record_model_role: str | None = None,
    repairs: int = 0,
    breaker_switches: list[dict] = (),
) -> list[SignalHit]:
    """
    Every signal for a document at the end of its run, in a fixed order.
    `parsed` says whether the record was built from a parse (False for
    type other, and for a parsed type whose every parse attempt failed).
    `breaker_switches` are the run's circuit breaker switches, one OP-3 hit
    each ({event, model, model_role}, as observability's Run notes them).
    `empty_pages` are pages whose transcription has no printed line
    (LC-02 too: an empty reply is never taken as a page read in full).
    `truncated_pages` and `parse_truncated` say which calls' prompts may
    have been cut to fit the context window (LC-18: a page's transcription
    request, or a part of the parse the record was built from).
    `marker_pages` are pages whose reading may have stopped at the
    transcription's end marker printed on the page (LC-21): the page's text
    layer holds the marker, or the reply had text after it.
    `header_conflicts` are the patient details and dates the parts of a
    split parse print differently (LC-20, domains.medical.parts.header_conflicts):
    one hit each, on the document, naming the field and the parts (from 1).
    """
    hits: list[SignalHit] = []
    if record is not None:
        hits += unreadable(record)
    hits += page_hits(
        capped_pages=capped_pages,
        empty_pages=empty_pages,
        truncated_pages=truncated_pages,
        parse_truncated=parse_truncated,
        marker_pages=marker_pages,
    )
    hits += [
        SignalHit(
            signal="LC-20",
            field=c["field"],
            details={"parts": ", ".join(str(i + 1) for i in c["parts"])},
        )
        for c in header_conflicts
    ]
    hits += from_findings(findings)
    if doc_type in PARSE_MODELS and not parsed:
        hits.append(SignalHit(signal="LC-08"))
    if (
        parsed
        and record is not None
        and record.document.derived.date_source is DateSource.UNDATED
    ):
        hits.append(SignalHit(signal="LC-12"))
    if doc_type is DocumentType.OTHER:
        hits.append(SignalHit(signal="LC-14"))
    hits += run_hits(
        classify_disagree=classify_disagree,
        text_layer=None if record is None else record.document.has_text_layer,
        parsed=parsed,
        record_model_role=record_model_role,
        repairs=repairs,
        breaker_switches=breaker_switches,
    )
    return hits


def apply(record: DocumentRecord, hits: list[SignalHit]) -> None:
    """
    Mark the record's items from the routing hits: an item with a hit is
    low confidence with its reasons, every other item validated. Hits on
    the document (or on an item id the record doesn't have) go on the
    document's provenance. Every holder must already have a provenance
    (observability.stamp). Info, operational and model-judged hits don't
    change the record; they are stored with the run.
    """
    holders: dict[str | None, Provenance] = {None: record.document.provenance}
    if record.patient is not None:
        holders["patient"] = record.patient.provenance
    for item in record.items():
        holders[item.id] = item.provenance
    mark(holders, hits)


def _patient_context(record, *, expected, peers=None) -> list[Finding]:
    """Validator 9 alone, on a type that is parsed (as validate runs it)."""
    from domains.medical.record.printed import PARSE_MODELS
    from domains.medical.validators.patient import check_patient_match

    if record.document.type not in PARSE_MODELS:
        return []
    return check_patient_match(record, expected)


# The patient-match check's signals depend on whose folder the document is
# in: re-checked when it is moved or the folder's details change.
CONTEXT = ContextChecks(
    signals=frozenset({"LC-13", "LC-22"}),
    check=_patient_context,
    hits=from_findings,
)
