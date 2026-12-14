"""
The low-confidence signals (pipeline/signals.py, and the medical pack's
domains/medical/signals.py): the catalogue, which finding raises which
signal at which level, the signals read from the run itself, and how
routing hits mark the record. One test (or test case) per signal.
"""

from datetime import date

import pytest

from dataset_records import DOCS, PARSED_IDS, expected_patient, keyed_record
from observability import stamp
from domains.medical import signals
from pipeline import signals as core
from pipeline.signals import SIGNALS, Kind, SignalHit, needs_review
from record.common import ItemStatus, Provenance
from domains.medical.record.document import DocumentDates
from domains.medical.record.printed import DocumentType
from domains.medical.validators import Finding, Severity, Validator, validate

LAB, RX, OTHER = DocumentType.LAB_REPORT, DocumentType.PRESCRIPTION, DocumentType.OTHER
TODAY = date(2026, 11, 9)


def collect(**kw):
    args = {"doc_type": LAB, "record": None, "parsed": True, "findings": []}
    return signals.collect(**(args | kw))


def ids(hits) -> list[str]:
    return [h.signal for h in hits]


def stamped(record):
    stamp(record, Provenance(run_id="run", node="parse"))
    return record


def finding(validator, severity, item_id=None, field=None):
    return Finding(validator=validator, severity=severity, message="m",
                   item_id=item_id, field=field)  # fmt: skip


# -------------------------------------------------------------------
# The catalogue
# -------------------------------------------------------------------
def test_the_catalogue_is_the_documented_list():
    # LC-01..24 are the medical pack's and the core's; LC-30, 31 and 33 the
    # core's routing to a domain; LC-40..51 the invoice pack's.
    routing = {f"LC-{n:02}" for n in [*range(1, 25), 30, 31, 32, 33, *range(40, 52)]}
    info = {"LC-I1", "LC-I2", "LC-I3"}
    assert {s for s, v in SIGNALS.items() if v.kind is Kind.ROUTING} == routing
    assert {s for s, v in SIGNALS.items() if v.kind is Kind.INFO} == info
    assert {s for s, v in SIGNALS.items() if v.kind is Kind.OPERATIONAL} == {
        "OP-1", "OP-2", "OP-3"
    }  # fmt: skip
    assert {s for s, v in SIGNALS.items() if v.kind is Kind.MODEL_JUDGED} == {
        "MJ-1", "MJ-2"
    }  # fmt: skip
    assert all(v.reason.strip() and v.id == s for s, v in SIGNALS.items())


@pytest.mark.parametrize("signal", ["LC-I1", "LC-I2", "LC-I3", "OP-1", "OP-2",
                                    "OP-3", "MJ-1", "MJ-2"])  # fmt: skip
def test_info_operational_and_model_judged_signals_never_route(signal):
    hit = SignalHit(signal=signal)
    assert not hit.routes
    assert not needs_review([hit])


def test_a_reason_names_its_signal_and_field():
    hit = SignalHit(signal="LC-04", item_id="obs-1", field="value_text")
    assert hit.reason == f"LC-04 [value_text]: {SIGNALS['LC-04'].reason}"
    assert SignalHit(signal="LC-12").reason == f"LC-12: {SIGNALS['LC-12'].reason}"


# -------------------------------------------------------------------
# Findings
# -------------------------------------------------------------------
V, S = Validator, Severity


@pytest.mark.parametrize(
    "found, signal, item",
    [
        (finding(V.SOURCE_TEXT, S.ERROR, "obs-1", "value_text"), "LC-04", "obs-1"),
        (finding(V.SOURCE_TEXT, S.ERROR, "document", "facility"), "LC-04", None),
        (finding(V.TEXT_LAYER, S.FLAG, "obs-2", "unit"), "LC-03", "obs-2"),
        (finding(V.UNITS_RANGES, S.FLAG, "obs-1", "unit"), "LC-09", "obs-1"),
        (finding(V.UNITS_RANGES, S.INFO, "obs-1", "unit"), "LC-I3", "obs-1"),
        (finding(V.RANGE_BOUND, S.FLAG, "obs-2", "value_text"), "LC-16", "obs-2"),
        (finding(V.FLAG_AGREEMENT, S.FLAG, "obs-3", "flag_printed"), "LC-10", "obs-3"),
        (finding(V.FLAG_AGREEMENT, S.INFO, "obs-3", "flag_printed"), "LC-I3", "obs-3"),
        (finding(V.REMARK_PLACEMENT, S.ERROR, "rem-1", "scope"), "LC-07", "rem-1"),
        (finding(V.MEDICINE_COVERAGE, S.ERROR, "med-1", "citation"), "LC-05", "med-1"),
        (finding(V.MEDICINE_COVERAGE, S.ERROR), "LC-06", None),
        (finding(V.RESULT_COVERAGE, S.ERROR), "LC-17", None),
        (finding(V.DATES, S.FLAG, "document", "report_date"), "LC-11", None),
        (finding(V.DATES, S.FLAG, "patient", "date_of_birth"), "LC-11", "patient"),
        (finding(V.COVERAGE, S.INFO), "LC-I2", None),
        (finding(V.PATIENT_MATCH, S.FLAG, "patient", "name"), "LC-13", None),
    ],
    ids=[
        "LC-04",
        "LC-04-header",
        "LC-03",
        "LC-09",
        "LC-I3-range",
        "LC-16",
        "LC-10",
        "LC-I3-flag",
        "LC-07",
        "LC-05",
        "LC-06",
        "LC-17",
        "LC-11",
        "LC-11-patient",
        "LC-I2",
        "LC-13",
    ],  # fmt: skip
)
def test_each_finding_raises_its_signal_at_its_level(found, signal, item):
    [hit] = signals.from_findings([found])
    assert (hit.signal, hit.item_id, hit.field, hit.finding) == (
        signal, item, found.field, 0
    )  # fmt: skip


def test_hits_point_at_their_findings():
    found = [finding(V.COVERAGE, S.INFO), finding(V.SOURCE_TEXT, S.ERROR, "obs-1")]
    assert [h.finding for h in signals.from_findings(found)] == [0, 1]


# -------------------------------------------------------------------
# Signals read from the run
# -------------------------------------------------------------------
def test_lc01_an_item_citing_an_unreadable_line():
    record = keyed_record("d09")
    o = record.observations[0]
    line = o.printed.citation.first_line
    page = record.pages[o.printed.citation.page - 1]
    page.lines[line - 1] += " [unreadable]"

    hits = [h for h in collect(record=record) if h.signal == "LC-01"]

    assert [(h.item_id, h.field) for h in hits] == [(o.id, None)]


def test_lc01_a_header_value_on_an_unreadable_line_is_on_the_document():
    record = keyed_record("d09")
    c = record.document.printed.facility.citation
    record.pages[c.page - 1].lines[c.first_line - 1] = "[unreadable]"

    hits = [h for h in collect(record=record) if h.signal == "LC-01"]

    assert [(h.item_id, h.field) for h in hits] == [(None, "facility")]


def test_lc01_an_unreadable_line_no_item_cites_is_on_the_document():
    # What couldn't be read may be a value the record lacks, so it routes.
    record = keyed_record("d09")
    cited = {
        (c.page, n)
        for _, _, c in signals.item_citations(record)
        for n in range(c.first_line, c.last_line + 1)
    }
    page = record.pages[0]
    free = next(n for n in range(1, len(page.lines) + 1) if (1, n) not in cited)
    page.lines[free - 1] = "Impression: [unreadable]"

    hits = [h for h in collect(record=record) if h.signal == "LC-01"]

    assert [(h.item_id, h.details) for h in hits] == [(None, {"page": 1, "line": free})]
    assert needs_review(hits)


def test_lc01_a_cited_unreadable_line_is_not_raised_twice():
    record = keyed_record("d09")
    o = record.observations[0]
    c = o.printed.citation
    record.pages[c.page - 1].lines[c.first_line - 1] += " [unreadable]"

    hits = [h for h in collect(record=record) if h.signal == "LC-01"]

    assert [h.item_id for h in hits] == [o.id]


def test_lc20_each_detail_the_parts_print_differently():
    conflicts = [{"field": "patient.name", "parts": [0, 2]}]

    hits = [h for h in collect(header_conflicts=conflicts) if h.signal == "LC-20"]

    assert [(h.item_id, h.field, h.details) for h in hits] == [
        (None, "patient.name", {"parts": "1, 3"})
    ]
    assert needs_review(hits)


def test_lc02_each_capped_page():
    hits = [h for h in collect(capped_pages=[1, 3]) if h.signal == "LC-02"]
    assert [h.details for h in hits] == [{"page": 1}, {"page": 3}]


def test_lc02_each_page_read_as_empty():
    hits = [h for h in collect(empty_pages=[2]) if h.signal == "LC-02"]
    assert [h.details for h in hits] == [{"page": 2, "reason": "no lines read"}]


@pytest.mark.parametrize("doc_type", [LAB, RX])
def test_lc08_a_parsed_type_without_a_parse(doc_type):
    assert "LC-08" in ids(collect(doc_type=doc_type, parsed=False))
    assert "LC-08" not in ids(collect(doc_type=doc_type, parsed=True))


def test_lc12_an_undated_parsed_document():
    record = keyed_record("d09")
    record.document.derived = DocumentDates()
    assert "LC-12" in ids(collect(record=record))
    assert "LC-12" not in ids(collect(record=keyed_record("d09")))


def test_lc12_does_not_repeat_lc08_for_a_record_without_a_parse():
    record = keyed_record("d17")  # pages only, undated
    assert ids(collect(doc_type=LAB, record=record, parsed=False)).count("LC-12") == 0


def test_lc14_type_other():
    hits = ids(collect(doc_type=OTHER, record=keyed_record("d17"), parsed=False))
    assert "LC-14" in hits and "LC-08" not in hits


def test_lc15_the_classifier_disagreeing():
    assert "LC-15" in ids(collect(classify_disagree=True))
    assert "LC-15" not in ids(collect())


def test_lc_i1_no_text_layer():
    assert not DOCS["d03"]["has_text_layer"]
    assert "LC-I1" in ids(collect(record=keyed_record("d03")))
    assert "LC-I1" not in ids(collect(record=keyed_record("d09")))


def test_op1_a_record_from_the_fallback_model():
    record = keyed_record("d09")
    assert "OP-1" in ids(collect(record=record, record_model_role="fallback"))
    assert "OP-1" not in ids(collect(record=record, record_model_role="primary"))


def test_op2_the_number_of_repairs():
    [hit] = [h for h in collect(repairs=2) if h.signal == "OP-2"]
    assert hit.details == {"repairs": 2}
    assert "OP-2" not in ids(collect(repairs=0))


def test_op3_one_hit_per_breaker_switch_and_none_routes():
    switches = [
        {"event": "model_disabled", "model": "m", "model_role": "primary"},
        {"event": "model_restored", "model": "m", "model_role": "primary"},
    ]
    hits = [h for h in collect(breaker_switches=switches) if h.signal == "OP-3"]
    assert [h.details for h in hits] == switches
    assert not any(h.routes for h in hits)
    assert "OP-3" not in ids(collect())


@pytest.mark.parametrize("doc_id", PARSED_IDS)
def test_a_dataset_key_routes_only_where_the_dataset_says(doc_id):
    record = keyed_record(doc_id)
    findings = validate(record, expected_patient=expected_patient(doc_id), today=TODAY)

    hits = collect(doc_type=record.document.type, record=record, findings=findings)

    routing = sorted({h.signal for h in hits if h.routes})
    cases = DOCS[doc_id]["cases"]
    expected = (["LC-13"] if doc_id == "d16" else []) + (
        ["LC-12"] if "undated" in cases else []
    )
    assert routing == sorted(expected)


# -------------------------------------------------------------------
# Marking the record
# -------------------------------------------------------------------
def test_routing_hits_mark_their_items_and_the_rest_are_validated():
    record = stamped(keyed_record("d09"))
    first, second = record.observations[0], record.observations[1]
    hits = [
        SignalHit(signal="LC-04", item_id=first.id, field="value_text"),
        SignalHit(signal="LC-10", item_id=first.id, field="flag_printed"),
        SignalHit(signal="LC-I3", item_id=second.id, field="unit"),  # info
    ]

    signals.apply(record, hits)

    assert first.provenance.status is ItemStatus.LOW_CONFIDENCE
    assert first.provenance.low_confidence_reasons == [hits[0].reason, hits[1].reason]
    assert second.provenance.status is ItemStatus.VALIDATED
    assert second.provenance.low_confidence_reasons == []
    assert record.document.provenance.status is ItemStatus.VALIDATED
    assert record.patient.provenance.status is ItemStatus.VALIDATED
    assert all(
        i.provenance.status is ItemStatus.VALIDATED
        for i in record.items()
        if i is not first
    )


def test_document_and_patient_hits_go_on_their_own_provenance():
    record = stamped(keyed_record("d09"))
    hits = [
        SignalHit(signal="LC-12"),
        SignalHit(signal="LC-11", item_id="patient", field="date_of_birth"),
        SignalHit(signal="LC-04", item_id="no-such-item"),
    ]

    signals.apply(record, hits)

    assert record.document.provenance.low_confidence_reasons == [
        hits[0].reason, hits[2].reason
    ]  # fmt: skip
    assert record.patient.provenance.low_confidence_reasons == [hits[1].reason]
    assert record.patient.provenance.status is ItemStatus.LOW_CONFIDENCE


def test_the_same_reason_is_kept_once():
    record = stamped(keyed_record("d09"))
    hit = SignalHit(signal="LC-02", details={"page": 1})

    signals.apply(record, [hit, hit.model_copy(update={"details": {"page": 2}})])

    assert record.document.provenance.low_confidence_reasons == [hit.reason]


def test_apply_needs_a_stamped_record():
    with pytest.raises(ValueError, match="stamp"):
        signals.apply(keyed_record("d09"), [])


def test_a_marked_record_still_validates():
    record = stamped(keyed_record("d09"))
    signals.apply(record, [SignalHit(signal="LC-04", item_id="obs-1")])
    type(record).model_validate(record.model_dump())


def test_a_page_read_short_at_a_printed_end_marker_routes():
    (hit,) = [h for h in collect(marker_pages=[2]) if h.signal == "LC-21"]
    assert hit.routes and hit.item_id is None and hit.details == {"page": 2}


# What every pack's collection shares (pipeline/signals.py) ------------------
def test_page_hits_come_in_a_fixed_order():
    hits = core.page_hits(
        capped_pages=[3],
        empty_pages=[4],
        truncated_pages=[5],
        parse_truncated=True,
        marker_pages=[6],
    )
    assert [(h.signal, h.details) for h in hits] == [
        ("LC-02", {"page": 3}),
        ("LC-02", {"page": 4, "reason": "no lines read"}),
        ("LC-18", {"page": 5}),
        ("LC-18", {"step": "parse"}),
        ("LC-21", {"page": 6}),
    ]
    assert core.page_hits() == []


def test_run_hits_come_in_a_fixed_order():
    switch = {"event": "open", "model": "m", "model_role": "primary"}
    hits = core.run_hits(
        classify_disagree=True,
        text_layer=False,
        parsed=True,
        record_model_role="fallback",
        repairs=2,
        breaker_switches=[switch],
    )
    assert ids(hits) == ["LC-15", "LC-I1", "OP-1", "OP-2", "OP-3"]
    assert hits[3].details == {"repairs": 2} and hits[4].details == switch
    # No record (text_layer None) raises no LC-I1; an unparsed record no OP-1.
    assert core.run_hits(text_layer=None, record_model_role="fallback") == []


def test_finding_hits_put_document_level_signals_on_the_document():
    findings = [
        finding(Validator.SOURCE_TEXT, Severity.ERROR, "obs-1", "value"),
        finding(Validator.DATES, Severity.FLAG, "obs-2"),
        finding(Validator.SOURCE_TEXT, Severity.ERROR, "document", "date"),
    ]
    signal_of = {Validator.SOURCE_TEXT: "LC-04", Validator.DATES: "LC-11"}.get
    hits = core.finding_hits(findings, lambda f: signal_of(f.validator), {"LC-11"})
    assert [(h.signal, h.item_id, h.field, h.finding) for h in hits] == [
        ("LC-04", "obs-1", "value", 0),
        ("LC-11", None, None, 1),
        ("LC-04", None, "date", 2),
    ]


def test_mark_refuses_an_unstamped_holder():
    with pytest.raises(ValueError, match="stamp"):
        core.mark({None: None}, [])


def test_mark_puts_a_hit_on_an_unknown_item_on_the_document():
    document, item = Provenance(run_id="r", node="n"), Provenance(run_id="r", node="n")
    core.mark(
        {None: document, "obs-1": item},
        [
            SignalHit(signal="LC-04", item_id="obs-9"),
            SignalHit(signal="LC-04", item_id="obs-9"),  # one reason, not two
            SignalHit(signal="LC-I1"),  # info: marks nothing
        ],
    )
    assert document.status is ItemStatus.LOW_CONFIDENCE
    assert document.low_confidence_reasons == [SignalHit(signal="LC-04").reason]
    assert (item.status, item.low_confidence_reasons) == (ItemStatus.VALIDATED, [])


# -------------------------------------------------------------------
# The one table, assembled from the core's rows and every pack's
# -------------------------------------------------------------------
# A frozen copy of every row, in the table's order: moving a row between
# the core and a pack must not change its id, kind or reason.
FROZEN = [
    ("LC-01", "routing", "The page marks this text as unreadable."),
    ("LC-02", "routing", "A page was not fully transcribed; content may be missing."),
    ("LC-03", "routing", "The value differs from the PDF's own text."),
    ("LC-04", "routing", "The value is not on the line it cites."),
    ("LC-05", "routing", "This medicine is not on a line that holds a medicine."),
    ("LC-06", "routing", "A medicine line has no entry in the record."),
    ("LC-07", "routing", "The remark is not printed by the test or panel it is on."),
    ("LC-08", "routing", "The document could not be parsed into a record."),
    ("LC-09", "routing", "Units or reference ranges are inconsistent."),
    (
        "LC-10",
        "routing",
        "The printed flag differs from the flag computed from the range.",
    ),
    ("LC-11", "routing", "A date is impossible, or out of order."),
    ("LC-12", "routing", "The document is undated."),
    ("LC-13", "routing", "The printed patient does not match the patient uploaded to."),
    ("LC-14", "routing", "Document type not supported; not parsed."),
    ("LC-15", "routing", "The model's document type and the keyword check disagree."),
    ("LC-16", "routing", "The value may have been read from its own reference range."),
    ("LC-17", "routing", "A row of a results table has no result in the record."),
    (
        "LC-18",
        "routing",
        "A model's input may have been cut short; content may be missing.",
    ),
    ("LC-19", "routing", "This item is in the record twice, read from the same lines."),
    (
        "LC-20",
        "routing",
        "Pages of the document print different patient details or dates.",
    ),
    (
        "LC-21",
        "routing",
        "The page prints the end-of-page marker; its reading may stop early.",
    ),
    (
        "LC-22",
        "routing",
        "No patient name, ID or date of birth was read; the patient is not confirmed.",
    ),
    (
        "LC-23",
        "routing",
        "A printed part is in the wrong field: a strength in the name, a frequency as the dose, a flag in the value, a unit left out, or an allergy without its own parts.",
    ),
    (
        "LC-24",
        "routing",
        "The result is read from a table's header, not a row of results.",
    ),
    ("LC-30", "routing", "The domain was chosen by the embedding model; confirm it."),
    (
        "LC-31",
        "routing",
        "Pages of the document read as different domains; choose its domain.",
    ),
    (
        "LC-32",
        "routing",
        "No name could be read to file the document; choose its folder.",
    ),
    ("LC-33", "routing", "The domain could not be decided; choose it."),
    ("LC-40", "routing", "Quantity times unit price is not the line's amount."),
    ("LC-41", "routing", "The line amounts don't add up to the subtotal."),
    (
        "LC-42",
        "routing",
        "The subtotal, taxes, cess and round-off don't add up to the total.",
    ),
    ("LC-43", "routing", "A tax amount is not its rate times the taxable amount."),
    ("LC-44", "routing", "A GSTIN's format or check character is wrong."),
    (
        "LC-45",
        "routing",
        "The taxes don't fit the supply: CGST and SGST in equal halves within a state, IGST between states.",
    ),
    ("LC-46", "routing", "The due date is before the invoice date."),
    (
        "LC-47",
        "routing",
        "The invoice number, date, vendor, buyer or total was not read.",
    ),
    (
        "LC-48",
        "routing",
        "Another invoice has the same vendor and number.",
    ),
    (
        "LC-49",
        "routing",
        "A vendor's or buyer's name was read with the transcription's markup,"
        ' or is a label such as "Bill To:".',
    ),
    ("LC-50", "routing", "A state or place of supply as read names no state."),
    ("LC-51", "routing", "A tax rate or its taxable base is missing or unusable."),
    ("LC-I1", "info", "No PDF text layer, so the reading has no independent check."),
    ("LC-I2", "info", "Transcription lines that no extracted item uses."),
    ("LC-I3", "info", "A range, flag or unit that code could not read."),
    ("OP-1", "operational", "The fallback model produced the record."),
    ("OP-2", "operational", "The parse was repaired before it passed."),
    (
        "OP-3",
        "operational",
        "A model was switched off or back on by the circuit breaker.",
    ),
    (
        "MJ-1",
        "model_judged",
        "A judge model's score for the extraction (not calibrated).",
    ),
    (
        "MJ-2",
        "model_judged",
        "The two models read the value differently (not calibrated).",
    ),
]


def test_the_assembled_table_is_unchanged_row_for_row():
    assert [(s.id, s.kind.value, s.reason) for s in SIGNALS.values()] == FROZEN


def test_every_pack_lists_its_own_signals_and_the_core_its_own():
    import domains

    core_ids = {s.id for s in core.CORE_SIGNALS}
    pack_ids = {
        name: {s.id for s in pack.signal_rows} for name, pack in domains.packs().items()
    }
    assert "LC-13" in pack_ids["medical"] and "LC-48" in pack_ids["finance"]
    assert "LC-04" in core_ids and "OP-1" in core_ids
    every = [core_ids, *pack_ids.values()]
    assert sum(len(ids) for ids in every) == len(SIGNALS)


def test_a_signal_listed_twice_is_refused(monkeypatch):
    import domains

    pack = domains.packs()["finance"]
    monkeypatch.setattr(
        type(pack),
        "signal_rows",
        pack.signal_rows + core.CORE_SIGNALS[:1],
        raising=False,
    )
    with pytest.raises(ValueError, match="LC-01 is listed twice"):
        dict(core.SignalTable(core.CORE_SIGNALS))
