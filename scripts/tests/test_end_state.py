"""A document's end state from its stored record (pipeline/end_state.py)."""

from datetime import datetime

import pytest

from domains.medical.record.document import DocumentRecord
from domains.medical.signals import apply
from observability.provenance import stamp
from pipeline import end_state as es
from pipeline.signals import SIGNALS, SignalHit, needs_review
from record.common import ItemStatus, Provenance
from record_examples import cbc_record, provenance


def a_record() -> DocumentRecord:
    record = DocumentRecord.model_validate(cbc_record())
    stamp(record, Provenance(**provenance()), overwrite=True)
    return record


ROUTING = sorted(sid for sid, row in SIGNALS.items() if row.routes)
NOT_ROUTING = sorted(sid for sid, row in SIGNALS.items() if not row.routes)


def hit_sets(record):
    item = next(record.items()).id
    yield []
    for sid in ROUTING[:6] + ["LC-30", "LC-32"]:
        yield [SignalHit(signal=sid)]
        yield [SignalHit(signal=sid, item_id=item)]
    for sid in NOT_ROUTING[:6]:
        yield [SignalHit(signal=sid)]
    yield [SignalHit(signal=ROUTING[0]), SignalHit(signal=NOT_ROUTING[0])]
    yield [SignalHit(signal="LC-30", item_id="no-such-item")]


def test_the_end_state_is_finish_s_rule_on_every_hit_set():
    for hits in hit_sets(a_record()):
        record = a_record()
        apply(record, hits)
        want = "needs_review" if needs_review(hits) else "checks_passed"
        assert es.end_state(record) == want, hits


def test_a_reviewed_holder_keeps_the_document_in_review_until_sign_off():
    record = a_record()
    item = next(record.items())
    apply(record, [SignalHit(signal="LC-30", item_id=item.id)])
    p = item.provenance
    p.status = ItemStatus.CLINICIAN_CONFIRMED
    p.reviewed_by, p.reviewed_at = "Dr Test", datetime(2026, 1, 1)
    assert es.end_state(record) == "needs_review"


def test_resolving_the_only_signal_passes_the_document():
    record = a_record()
    apply(record, [SignalHit(signal="LC-30")])
    assert es.signals_held(record) == {"LC-30"}
    assert es.resolve(record, "LC-30") == 1
    assert es.end_state(record) == "checks_passed"
    assert record.document.provenance.status is ItemStatus.VALIDATED
    DocumentRecord.model_validate(record.model_dump(mode="json"))  # still valid


def test_resolving_one_signal_keeps_the_others():
    record = a_record()
    item = next(record.items()).id
    other = next(s for s in ROUTING if s not in ("LC-30",))
    apply(record, [SignalHit(signal="LC-30"), SignalHit(signal=other, item_id=item)])
    es.resolve(record, "LC-30")
    assert es.signals_held(record) == {other}
    assert es.end_state(record) == "needs_review"


def test_a_signal_the_record_does_not_hold_is_refused():
    record = a_record()
    apply(record, [SignalHit(signal="LC-32")])
    with pytest.raises(ValueError):
        es.resolve(record, "LC-30")


def test_signal_ids_are_read_from_reasons():
    assert es.signal_of("LC-30: The domain was chosen") == "LC-30"
    assert es.signal_of("LC-I3 [value_text]: x") == "LC-I3"
    assert es.signal_of("free text") is None
