"""
The checks across documents: each fault-check scenario as a unit test, the
reason-replacing rule, and the re-check job on the database (both invoices
of a duplicate in one job, a lost lease writing nothing, the audit row, a
corrected name filed again unless a person placed the document, a delete
re-checking the documents that named it).
"""

import json
from datetime import datetime, timezone

import psycopg
import pytest

import document_jobs as jobs
import domains
from evals import crosscheck_faultcheck as cross
from pipeline import end_state as ends
from pipeline import recheck
from pipeline.signals import SignalHit
from record.common import ItemStatus
from test_new_model_jobs import an_account, invoice_file, upload

FINANCE = domains.get("finance")


@pytest.mark.parametrize("scenario", cross.SCENARIOS, ids=lambda s: s.name)
def test_each_cross_document_scenario_behaves(scenario):
    assert scenario.run()


def test_the_fault_check_gate_holds_its_baseline():
    baseline = json.loads(cross.BASELINE.read_text(encoding="utf-8"))
    assert cross.gate(cross.run(), baseline) == []
    assert cross.gate({"peer_deleted": False}, baseline)


def test_only_the_context_reasons_are_replaced():
    record = FINANCE.stored_record(
        cross.flagged(cross.invoice("i13"), "LC-48", "LC-42")
    )
    added, removed = recheck.replace_reasons(
        record, frozenset({"LC-48"}), [SignalHit(signal="LC-48")]
    )
    assert (added, removed) == ((), ())  # the same duplicate: nothing changes
    added, removed = recheck.replace_reasons(record, frozenset({"LC-48"}), [])
    assert [ends.signal_of(r) for r in removed] == ["LC-48"] and added == ()
    p = record.document.provenance
    assert [ends.signal_of(r) for r in p.low_confidence_reasons] == ["LC-42"]
    assert p.status is ItemStatus.LOW_CONFIDENCE


def test_a_review_is_restored_when_the_new_reason_goes_away():
    record = FINANCE.stored_record(cross.invoice("i04"))
    p = record.document.provenance
    record.document.provenance = p.model_copy(
        update={
            "status": ItemStatus.CLINICIAN_CONFIRMED,
            "reviewed_by": "someone",
            "reviewed_at": datetime(2026, 12, 10, tzinfo=timezone.utc),
        }
    )
    recheck.replace_reasons(record, frozenset({"LC-48"}), [SignalHit(signal="LC-48")])
    assert record.document.provenance.status is ItemStatus.LOW_CONFIDENCE
    assert ends.end_state(record) == ends.NEEDS_REVIEW
    recheck.replace_reasons(record, frozenset({"LC-48"}), [])
    assert record.document.provenance.status is ItemStatus.CLINICIAN_CONFIRMED
    assert ends.end_state(record) == ends.CHECKS_PASSED


@pytest.mark.parametrize("status", ["processing", "failed", "uploaded"])
def test_a_document_not_at_an_end_state_keeps_its_status(status):
    record = FINANCE.stored_record(cross.invoice("i04"))
    assert recheck.next_status(status, record, ("x",)) == status


def test_every_pack_names_its_context_signals():
    assert domains.get("medical").context_checks.signals == {"LC-13", "LC-22"}
    assert FINANCE.context_checks.signals == {"LC-48"}
    assert FINANCE.context_checks.by_peers
    assert not domains.get("medical").context_checks.by_peers


# -------------------------------------------------------------------
# The job, on the database
# -------------------------------------------------------------------
def stored(
    db, doc_id: str, *, status="checks_passed", number=None, vendor=None, flags=()
):
    """An invoice uploaded to no case, filed by its vendor, its record stored."""
    document = upload(db, invoice_file(doc_id), domain="finance")
    data = cross.invoice(doc_id, number=number, vendor=vendor)
    data["document"]["document_id"] = document
    if flags:
        data = cross.flagged(data, *flags)
    db.execute(
        "INSERT INTO document_records (document_id, schema_version, record)"
        " VALUES (%s, %s, %s)",
        (document, data["schema_version"], psycopg.types.json.Jsonb(data)),
    )
    db.execute(
        "INSERT INTO insights (document_id, status) VALUES (%s, %s)", (document, status)
    )
    return document


def claimed(db, document, reason):
    assert jobs.enqueue_recheck(db, document, reason) == "queued"
    job = jobs.claim_next(db, "w")
    assert job.kind == "recheck" and job.reason == reason
    return job


def status_of(db, document) -> str:
    return db.execute(
        "SELECT status FROM insights WHERE document_id = %s", (document,)
    ).fetchone()[0]


def signals_of(db, document) -> set[str]:
    data = db.execute(
        "SELECT record FROM document_records WHERE document_id = %s", (document,)
    ).fetchone()[0]
    return ends.signals_held(FINANCE.stored_record(data))


@pytest.mark.db
def test_a_correction_that_collides_flags_both_invoices_in_one_job(db):
    a = stored(db, "i04")
    b = stored(db, "i12", number="LPH/1043")
    job = claimed(db, b, "corrected")
    changed = jobs.run_recheck(db, job, "w")
    assert {d for d, _ in changed} == {a, b}
    assert "LC-48" in signals_of(db, a) and "LC-48" in signals_of(db, b)
    assert status_of(db, a) == status_of(db, b) == "needs_review"
    rows = db.execute(
        "SELECT target_id, actor_id, details FROM audit_events"
        " WHERE action = 'document_rechecked' ORDER BY id"
    ).fetchall()
    assert {r[0] for r in rows} == {a, b} and all(r[1] is None for r in rows)
    assert set(rows[0][2]) == {
        "job_id", "reason", "signals_added", "signals_removed", "status_from",
        "status_to",
    }  # fmt: skip
    assert rows[0][2]["signals_added"] == 1 and rows[0][2]["reason"] == "corrected"


@pytest.mark.db
def test_a_deleted_invoice_clears_the_duplicate_it_was_part_of(db):
    a = stored(db, "i12", flags=("LC-48",), status="needs_review")
    b = stored(db, "i13", flags=("LC-48",), status="needs_review")
    db.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (a,))
    job = claimed(db, a, "deleted")
    changed = jobs.run_recheck(db, job, "w")
    assert [d for d, _ in changed] == [b]
    assert "LC-48" not in signals_of(db, b) and status_of(db, b) == "checks_passed"


@pytest.mark.db
def test_a_deleted_document_is_rechecked_only_for_its_delete(db):
    a = stored(db, "i12")
    db.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (a,))
    assert jobs.enqueue_recheck(db, a, "corrected") == "no_such_document"
    assert jobs.enqueue_recheck(db, a, "deleted") == "queued"
    assert jobs.enqueue_recheck(db, a, "deleted") == "already_queued"
    with pytest.raises(ValueError):
        jobs.enqueue_recheck(db, a, "because")


@pytest.mark.db
def test_a_re_check_that_lost_its_lease_writes_nothing(db):
    a = stored(db, "i04")
    b = stored(db, "i12", number="LPH/1043")
    job = claimed(db, b, "corrected")
    db.execute("UPDATE jobs SET lease_until = now() - interval '1 second'")
    with pytest.raises(jobs.LostClaim):
        jobs.run_recheck(db, job, "w")
    assert signals_of(db, a) == signals_of(db, b) == set()
    assert status_of(db, b) == "checks_passed"


@pytest.mark.db
def test_a_verified_invoice_that_becomes_a_duplicate_goes_back_to_review(db):
    stored(db, "i04")
    b = stored(db, "i12", number="LPH/1043", status="verified")
    jobs.run_recheck(db, claimed(db, b, "corrected"), "w")
    assert status_of(db, b) == "needs_review"


@pytest.mark.db
def test_a_processing_document_is_left_to_its_run(db):
    stored(db, "i04")
    b = stored(db, "i12", number="LPH/1043", status="processing")
    changed = jobs.run_recheck(db, claimed(db, b, "corrected"), "w")
    assert b not in {d for d, _ in changed} and status_of(db, b) == "processing"


def folder_of(db, document):
    return db.execute(
        "SELECT f.name, d.placed FROM documents d JOIN folders f ON f.id = d.folder_id"
        " WHERE d.id = %s",
        (document,),
    ).fetchone()


@pytest.mark.db
def test_a_corrected_vendor_name_files_the_invoice_again(db):
    b = stored(db, "i04", vendor="Lotus Printers")
    org, _ = an_account(db)
    old = db.execute(
        "INSERT INTO folders (org_id, kind, domain, name) VALUES"
        " (%s, 'entity', 'finance', 'Lotus Print House') RETURNING id",
        (org,),
    ).fetchone()[0]
    db.execute("UPDATE documents SET folder_id = %s WHERE id = %s", (old, b))
    jobs.run_recheck(db, claimed(db, b, "corrected"), "w")
    assert folder_of(db, b) == ("Lotus Printers", False)
    decided_by, evidence = db.execute(
        "SELECT decided_by, evidence FROM decisions WHERE document_id = %s"
        " AND kind = 'file' ORDER BY created_at DESC LIMIT 1",
        (b,),
    ).fetchone()
    assert decided_by == "rule" and evidence["after_correction"] is True


@pytest.mark.db
def test_a_placed_invoice_is_not_filed_again_after_a_correction(db):
    b = stored(db, "i04", vendor="Lotus Printers")
    org, _ = an_account(db)
    mine = db.execute(
        "INSERT INTO folders (org_id, kind, domain, name) VALUES"
        " (%s, 'entity', 'finance', 'Chosen by hand') RETURNING id",
        (org,),
    ).fetchone()[0]
    db.execute(
        "UPDATE documents SET folder_id = %s, placed = true WHERE id = %s", (mine, b)
    )
    jobs.run_recheck(db, claimed(db, b, "corrected"), "w")
    assert folder_of(db, b) == ("Chosen by hand", True)
    assert not db.execute(
        "SELECT 1 FROM decisions WHERE document_id = %s", (b,)
    ).fetchone()


@pytest.mark.db
def test_a_re_check_ends_its_job_and_another_can_wait_behind_it(db):
    b = stored(db, "i04")
    job = claimed(db, b, "filed")
    assert jobs.enqueue_recheck(db, b, "details") == "queued"  # waits behind it
    jobs.recheck_job(job, "w", heartbeat_s=60)
    assert (
        db.execute("SELECT status FROM jobs WHERE id = %s", (job.id,)).fetchone()[0]
        == "done"
    )


@pytest.mark.db
def test_a_moved_lab_report_is_checked_against_its_new_patient(db):
    from test_new_model_jobs import patient_folder, prescription_file

    org, _ = an_account(db)
    doc = upload(db, prescription_file(), domain="medical")
    meera = patient_folder(db, org, "d01")
    db.execute(
        "UPDATE documents SET folder_id = %s, placed = true WHERE id = %s", (meera, doc)
    )
    data = cross.lab_report("d06")
    data["document"]["document_id"] = doc
    db.execute(
        "INSERT INTO document_records (document_id, schema_version, record)"
        " VALUES (%s, %s, %s)",
        (doc, data["schema_version"], psycopg.types.json.Jsonb(data)),
    )
    db.execute(
        "INSERT INTO insights (document_id, status) VALUES (%s, 'checks_passed')",
        (doc,),
    )
    jobs.run_recheck(db, claimed(db, doc, "filed"), "w")
    record = domains.get("medical").stored_record(
        db.execute(
            "SELECT record FROM document_records WHERE document_id = %s", (doc,)
        ).fetchone()[0]
    )
    assert "LC-13" in ends.signals_held(record)
    assert status_of(db, doc) == "needs_review"
    # Its next run is checked against the same patient.
    expected = jobs.document_state(db, doc)["expected_patient"]
    assert expected.name == cross.medical.expected_patient("d01").name


def test_a_reason_stored_in_older_words_is_the_same_signal():
    record = FINANCE.stored_record(cross.invoice("i13"))
    old = "LC-48: Another invoice in this folder has the same vendor and number."
    record.document.provenance = record.document.provenance.model_copy(
        update={"low_confidence_reasons": [old], "status": ItemStatus.LOW_CONFIDENCE}
    )
    hits = [SignalHit(signal="LC-48")]
    assert recheck.replace_reasons(record, frozenset({"LC-48"}), hits) == ((), ())
    assert record.document.provenance.low_confidence_reasons == [old]


def test_new_context_requires_a_new_review_and_keeps_the_old_decision():
    from domains.medical.record.review import apply_review
    from domains.medical.summary.facts import SummaryInput, order_documents
    from record.review import ReviewError, ReviewRequest

    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    request = ReviewRequest(
        action="confirm", item_id="document", reviewer="reviewer", at=now
    )
    pack = cross.MEDICAL
    record = pack.stored_record(cross.flagged(cross.lab_report("d06"), "LC-17"))
    reviewed = apply_review(
        record, request.model_copy(update={"acknowledge": ["LC-17"]})
    ).record
    expected = cross.medical.expected_patient("d01")

    def move(record, status="verified", target=expected):
        return recheck.recheck(
            pack, record.model_dump(mode="json"), status=status, expected=target
        )

    changed = move(reviewed)
    assert changed.status_to == "needs_review"
    docs, _ = order_documents(
        [SummaryInput("doc", "file", now, changed.status_to, changed.record)]
    )
    assert docs[0].awaiting == 11
    assert not move(changed.record, "needs_review").changed
    with pytest.raises(ReviewError, match="LC-13"):
        apply_review(changed.record, request)
    accepted = apply_review(
        changed.record, request.model_copy(update={"acknowledge": ["LC-13"]})
    ).record
    assert not move(accepted).changed
    assert accepted.document.provenance.status is ItemStatus.CLINICIAN_CONFIRMED
    reverted = move(
        changed.record, "needs_review", cross.medical.expected_patient("d06")
    )
    assert reverted.record.document.provenance == reviewed.document.provenance


def test_a_new_duplicate_cannot_inherit_header_confirmation():
    from domains.finance.review import apply_review
    from record.review import ReviewError, ReviewRequest

    request = ReviewRequest(
        action="confirm",
        item_id="document",
        reviewer="reviewer",
        at=datetime.now(timezone.utc),
    )
    before = apply_review(
        FINANCE.stored_record(cross.invoice("i12", number="LPH/1043")), request
    ).record
    result = recheck.recheck(
        FINANCE,
        before.model_dump(mode="json"),
        status="verified",
        peers=cross.peers(cross.invoice("i04")),
    )
    with pytest.raises(ReviewError, match="LC-48"):
        apply_review(result.record, request)
    assert (
        apply_review(
            result.record, request.model_copy(update={"acknowledge": ["LC-48"]})
        ).flagged
        == 0
    )


def test_reopening_a_corrected_header_preserves_the_correction():
    from domains.medical.record.review import apply_review, reviewed_view
    from record.review import ReviewRequest

    pack = cross.MEDICAL
    record = pack.stored_record(cross.lab_report("d06"))
    request = ReviewRequest(
        action="correct",
        item_id="document",
        field="report_date",
        value="02/02/2025",
        reviewer="reviewer",
        at=datetime.now(timezone.utc),
    )
    reviewed = apply_review(record, request).record
    changed = recheck.recheck(
        pack,
        reviewed.model_dump(mode="json"),
        status="verified",
        expected=cross.medical.expected_patient("d01"),
    )
    assert changed.record.document.corrections == reviewed.document.corrections
    assert (
        reviewed_view(changed.record).document.derived
        == reviewed_view(reviewed).document.derived
    )
    confirm = ReviewRequest(
        action="confirm",
        item_id="document",
        acknowledge=["LC-13"],
        reviewer="reviewer",
        at=request.at,
    )
    assert (
        apply_review(changed.record, confirm).record.document.provenance.status
        is ItemStatus.CLINICIAN_CORRECTED
    )
