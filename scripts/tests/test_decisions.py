"""
The decision trail (observability/decisions.py): what a routing or filing
decision may hold, and what writing one does to the database.
"""

import psycopg
import pytest
from pydantic import ValidationError

from db_rows import add_patient
from observability import ClaimLost, start_run
from observability.decisions import (
    Decision,
    Evidence,
    LinesAt,
    PageOutcome,
    history,
    latest,
    record_decision,
    record_in_step,
)

DIGEST = "ab" * 32


def a_decision(document_id: str, **fields) -> Decision:
    values = {
        "document_id": document_id,
        "kind": "route",
        "outcome": "other",
        "decided_by": "rule",
        "evidence": Evidence(rules=("core.no_rule",), scores={"other": 1.0}),
    }
    return Decision(**{**values, **fields})


# Evidence ------------------------------------------------------------


def test_evidence_takes_rule_names_scores_digests_and_citations():
    evidence = Evidence(
        rules=("core.letterhead",),
        scores={"other": 2.0, "undecided": 0.0},
        pages=(PageOutcome(page=1, outcome="other", rules=("core.letterhead",)),),
        margin=0.12,
        margin_threshold=0.05,
        floor=0.3,
        model="nomic-embed-text:latest",
        model_digest=DIGEST,
        examples_hash=DIGEST[:16],
        key_hash=DIGEST,
        name_at=LinesAt(page=1, first_line=3, last_line=3),
        entity="patient",
        hint=True,
        hint_applied=False,
        source="owner",
        rules_outcome="mixed",
    )
    assert Evidence.model_validate_json(evidence.model_dump_json()) == evidence


@pytest.mark.parametrize(
    "fields",
    [
        {"rules": ("Asha Rao",)},
        {"rules": ("lab report header",)},
        {"rules": ("nowhere.rule",)},
        {"scores": {"Asha Rao": 1.0}},
        {"model": "Asha Rao"},
        {"model_digest": "not hex"},
        {"key_hash": "asha rao"},
        {"source": "Asha Rao"},
        {"entity": "person"},
        {"name": "Asha Rao"},
        {"note": "anything"},
        {"name_at": {"page": 1, "first_line": 2, "last_line": 2, "quote": "Asha"}},
        {"name_at": {"page": 1, "first_line": 3, "last_line": 2}},
        {"pages": [{"page": 1, "outcome": "Asha Rao"}]},
    ],
)
def test_evidence_refuses_free_text_and_names(fields):
    with pytest.raises(ValidationError):
        Evidence.model_validate(fields)


def test_a_route_outcome_is_a_domain_or_a_state():
    import domains

    for outcome in (*domains.names(), "other", "undecided", "mixed"):
        a_decision("00000000-0000-0000-0000-000000000000", outcome=outcome)
    with pytest.raises(ValidationError):
        a_decision("00000000-0000-0000-0000-000000000000", outcome="folder")


def test_a_decision_is_consistent():
    doc = "00000000-0000-0000-0000-000000000000"
    a_decision(doc, kind="file", outcome="unassigned")
    with pytest.raises(ValidationError):
        a_decision(doc, kind="file", outcome="other_place")
    with pytest.raises(ValidationError):  # a routing decision has no folder
        a_decision(doc, target_id=doc)
    with pytest.raises(ValidationError):  # only a person has an actor
        a_decision(doc, actor_id=doc)
    with pytest.raises(ValidationError):  # no model files a document
        a_decision(doc, kind="file", outcome="folder", decided_by="model")
    with pytest.raises(ValidationError):
        a_decision(doc, decided_by="clinician")


# The database ---------------------------------------------------------


def add_document(db) -> str:
    patient = add_patient(db)
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (patient_id, original_name, content_type, storage_path)"
            " VALUES (%s, 'report.pdf', 'application/pdf', '/tmp/x.pdf') RETURNING id",
            (patient,),
        )
        return str(cur.fetchone()[0])


def audit_rows(db, document_id) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT org_id IS NOT NULL, actor_id, action, target_type, outcome,"
            " details FROM audit_events WHERE target_id = %s ORDER BY id",
            (document_id,),
        )
        return cur.fetchall()


def test_a_decision_round_trips(db):
    doc = add_document(db)
    decision = a_decision(
        doc,
        evidence=Evidence(
            rules=("core.no_rule",),
            scores={"other": 1.0},
            name_at=LinesAt(page=2, first_line=1, last_line=2),
        ),
    )
    decision_id = record_decision(db, decision)

    got = latest(db, doc, "route")
    assert got.id == decision_id
    assert got.decision == decision
    assert latest(db, doc, "file") is None


def test_the_latest_row_is_the_current_decision_and_history_keeps_all(db):
    doc = add_document(db)
    first = record_decision(db, a_decision(doc, outcome="undecided"))
    actor = db.execute("SELECT id FROM staff_users LIMIT 1").fetchone()[0]
    second = record_decision(
        db,
        a_decision(
            doc,
            outcome="other",
            decided_by="user",
            actor_id=str(actor),
            supersedes=first,
            evidence=Evidence(source="chosen"),
        ),
    )
    assert latest(db, doc, "route").id == second
    assert [r.id for r in history(db, doc)] == [first, second]
    assert history(db, doc)[1].decision.supersedes == first


def test_the_trail_refuses_update_and_delete(db):
    doc = add_document(db)
    record_decision(db, a_decision(doc))
    for statement in (
        "UPDATE decisions SET outcome = 'mixed'",
        "UPDATE decisions SET evidence = '{}'",
        "DELETE FROM decisions",
    ):
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            db.execute(statement)


def test_a_document_s_delete_takes_its_decisions_and_a_run_s_clears_its_id(db):
    doc = add_document(db)
    with start_run(doc, "test-1", pack="medical") as run:
        with run.step("route") as step:
            record_in_step(step, a_decision(doc))
        run.finish("checks_passed")
    db.execute("DELETE FROM pipeline_runs WHERE id = %s", (run.id,))
    row = db.execute("SELECT run_id, step_id FROM decisions").fetchone()
    assert row == (None, None)

    db.execute("DELETE FROM documents WHERE id = %s", (doc,))
    assert db.execute("SELECT count(*) FROM decisions").fetchone() == (0,)


def test_a_rule_s_decision_is_audited_with_no_actor_and_only_ids(db):
    doc = add_document(db)
    decision_id = record_decision(db, a_decision(doc))
    rows = audit_rows(db, doc)
    assert len(rows) == 1
    has_org, actor, action, target_type, outcome, details = rows[0]
    assert (has_org, actor, action, target_type, outcome) == (
        True,
        None,
        "document_routed",
        "document",
        "success",
    )
    assert details == {
        "decision_id": decision_id,
        "kind": "route",
        "outcome": "other",
        "decided_by": "rule",
        "run_id": None,
    }


def test_a_filing_decision_is_audited_as_filed_and_a_person_s_not_at_all(db):
    doc = add_document(db)
    record_decision(db, a_decision(doc, kind="file", outcome="unassigned"))
    record_decision(
        db,
        a_decision(
            doc, decided_by="user", outcome="other", evidence=Evidence(source="owner")
        ),
    )
    assert [r[2] for r in audit_rows(db, doc)] == ["document_filed"]


class Lost:
    def check(self, cur):
        raise ClaimLost("job taken over")


def test_a_decision_under_a_lost_claim_writes_nothing(db):
    doc = add_document(db)
    with pytest.raises(ClaimLost):
        record_decision(db, a_decision(doc), claim=Lost())
    assert db.execute("SELECT count(*) FROM decisions").fetchone() == (0,)
    assert audit_rows(db, doc) == []


def test_a_decision_in_a_step_carries_the_run_and_step_and_checks_its_claim(db):
    doc = add_document(db)
    with start_run(doc, "test-1", pack="medical") as run:
        with run.step("route") as step:
            decision_id, summary = record_in_step(step, a_decision(doc))
            assert summary == {
                "decision_id": decision_id,
                "kind": "route",
                "outcome": "other",
                "decided_by": "rule",
            }
            got = latest(db, doc, "route").decision
            assert (got.run_id, got.step_id) == (run.id, step.id)
            run.claim = Lost()
            with pytest.raises(ClaimLost):
                record_in_step(step, a_decision(doc, outcome="mixed"))
            run.claim = None
        run.finish("checks_passed")
    assert [r.decision.outcome for r in history(db, doc)] == ["other"]
