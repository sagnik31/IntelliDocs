"""
Filing (pipeline/filing.py and each pack's filing): the match keys, the
decision for placed, undecided, other and unassigned documents, LC-32, and
the decision written at finish with the record. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import json
from types import SimpleNamespace

import pytest

import domains
from db_rows import add_patient
from pipeline.state import initial_state
from dataset_records import key
from observability.decisions import Decision
from pipeline import filing, store
from pipeline import graph as pipeline_graph
from record.common import Citation, PrintedText
from test_route_step import (
    PRIMARY,
    letter,
    prescription,
    prescription_replies,
    routing_pages,
    run_row,
)

PATIENT = domains.get("medical").filing
VENDOR = domains.get("finance").filing


# ---------------------------------------------------------------------------
# Keys
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("title", ["Mr", "Mrs", "Ms", "Dr", "Shri", "Smt"])
def test_the_scope_s_six_titles_are_dropped(title):
    assert PATIENT.match_key(f"{title}. Meera Iyer") == "meera iyer"
    assert PATIENT.match_key(f"{title.upper()} Meera Iyer") == "meera iyer"


def test_a_patient_key_folds_case_width_and_punctuation_and_keeps_word_order():
    assert PATIENT.match_key("  MEERA   IYER ") == "meera iyer"
    assert PATIENT.match_key("Ｍeera Iyer") == "meera iyer"  # full-width M
    assert PATIENT.match_key("R.K. Sharma") == "r k sharma"
    assert PATIENT.match_key("Iyer Meera") == "iyer meera"


@pytest.mark.parametrize("name", ["", "  ", "Mrs.", "M. I.", "A R", "[unreadable]",
                                  "Meera [UNREADABLE]"])  # fmt: skip
def test_initials_titles_alone_and_unreadable_names_have_no_patient_key(name):
    assert PATIENT.match_key(name) is None


def test_filing_reads_a_name_as_the_patient_match_check_does():
    from domains.medical.validators.patient import name_tokens

    for name in ("Mrs. Meera Iyer", "Kumari Fatima  Shaikh", "Dr Arjun Menon"):
        assert PATIENT.match_key(name) == " ".join(name_tokens(name))


@pytest.mark.parametrize(
    "printed",
    ["Kaveri Office Supplies Pvt. Ltd.", "KAVERI OFFICE SUPPLIES PRIVATE LIMITED",
     "Kaveri Office Supplies (P) Ltd", "Kaveri Office Supplies Pvt Ltd",
     "Kaveri Office Supplies Ltd.", "Kaveri Office Supplies Limited",
     "Kaveri Office Supplies"],
)  # fmt: skip
def test_a_vendor_key_drops_the_company_suffix(printed):
    assert VENDOR.match_key(printed) == "kaveri office supplies"


def test_a_vendor_key_reads_ampersand_as_and():
    assert VENDOR.match_key("Mysore Electricals & Hardware") == VENDOR.match_key(
        "Mysore Electricals and Hardware"
    )
    assert VENDOR.match_key("Nimbus Cloud Services L.L.P.") == "nimbus cloud services"
    assert VENDOR.match_key("Acme OPC Private Limited") == "acme"


@pytest.mark.parametrize("name", ["", "Pvt. Ltd.", "Limited", "[unreadable]"])
def test_a_vendor_name_that_is_only_a_suffix_or_unreadable_has_no_key(name):
    assert VENDOR.match_key(name) is None


# ---------------------------------------------------------------------------
# The decision
# ---------------------------------------------------------------------------
class ByText:
    """A pack's filing reading a bare text as the record."""

    def __init__(self, inner):
        self.inner, self.entity, self.takes_hint = inner, inner.entity, inner.takes_hint

    def printed_name(self, record):
        return record

    def match_key(self, name):
        return self.inner.match_key(name)


def printed(text, page=2, first=4, last=4):
    if not text:  # a blank reading: no PrintedText holds an empty text
        return SimpleNamespace(text=text, citation=None)
    citation = Citation(page=page, first_line=first, last_line=last, quote=text or "x")
    return PrintedText(citation=citation, text=text)


def decide(text, *, domain="medical", placed=None, folders=None, pack_filing=None):
    pack_filing = pack_filing or ByText(domains.get(domain).filing)
    return filing.decide(
        domain=domain, filing=pack_filing,
        record=printed(text) if text is not None else None,
        placed=placed, folders=folders,
    )  # fmt: skip


def test_a_new_name_opens_a_new_folder_named_as_printed():
    got = decide("Mrs. Meera Iyer")
    assert (got.outcome, got.decided_by) == ("new_folder", "rule")
    assert got.display_name == "Mrs. Meera Iyer" and got.key == "meera iyer"
    assert got.evidence.entity == "patient"
    assert got.evidence.key_hash == filing.key_hash("meera iyer")
    assert got.evidence.name_at.model_dump() == {
        "page": 2, "first_line": 4, "last_line": 4,
    }  # fmt: skip
    # The trail keeps a hash and lines, never the name.
    decision = got.decision("doc-1")
    assert "meera" not in decision.model_dump_json().lower()
    assert filing.filing_hits(got) == []


def test_a_known_name_files_into_the_folder_that_holds_its_key():
    folders = {"f-2": {"rohan kulkarni"}, "f-1": {"meera iyer", "iyer meera"}}
    got = decide("MEERA IYER", folders=folders)
    assert (got.outcome, got.target_id) == ("folder", "f-1")


def test_no_readable_name_goes_to_unassigned_with_lc32():
    for text in (None, "", "M. I.", "[unreadable]"):
        got = decide(text)
        assert (got.outcome, got.decided_by) == ("unassigned", "rule")
        assert [h.signal for h in filing.filing_hits(got)] == ["LC-32"]


@pytest.mark.parametrize("placed", ["owner", "moved", "hint"])
def test_a_placed_document_is_a_person_s_decision_and_raises_nothing(placed):
    got = decide("[unreadable]", placed=placed)
    assert (got.outcome, got.decided_by) == ("folder", "user")
    assert got.evidence.source == placed
    assert filing.filing_hits(got) == []


def test_a_hint_the_pack_does_not_take_is_said_and_not_applied():
    got = decide("Kaveri Office Supplies Pvt. Ltd.", domain="finance", placed="hint")
    assert (got.outcome, got.decided_by) == ("new_folder", "rule")
    assert (got.evidence.hint, got.evidence.hint_applied) == (True, False)
    nameless = decide("", domain="finance", placed="hint")
    assert nameless.outcome == "unassigned" and filing.filing_hits(nameless)


def test_undecided_and_mixed_documents_are_not_filed_and_other_is_filed_nowhere():
    assert decide("Meera Iyer", domain="undecided", pack_filing=object()) is None
    assert decide("Meera Iyer", domain="mixed", pack_filing=object()) is None
    other = filing.decide(domain="other", filing=None, record=None, placed=None)
    assert (other.outcome, other.decided_by) == ("other", "rule")
    assert filing.filing_hits(other) == []


def test_an_unknown_placement_is_refused():
    with pytest.raises(ValueError):
        decide("Meera Iyer", placed="guessed")


def test_every_pack_offers_its_filing_and_the_stand_ins_none():
    assert {n: domains.get(n).filing.entity for n in domains.names()} == {
        "medical": "patient", "finance": "vendor",
    }  # fmt: skip
    assert all(domains.get(n).filing is None for n in domains.stand_ins())


@pytest.fixture
def document(db):
    """A documents row and the state that runs it (as test_route_step's)."""

    def make(path, *, domain, expected=None):
        with db.cursor() as cur:
            cur.execute(
                "INSERT INTO documents (patient_id, original_name, content_type,"
                " storage_path) VALUES (%s, 'a', 'application/pdf', '/x')"
                " RETURNING id",
                (add_patient(db),),
            )
            document_id = str(cur.fetchone()[0])
        return initial_state(
            document_id, file_path=str(path), uploaded_by="Dr Test",
            expected_patient=expected, domain=domain,
        )  # fmt: skip

    return make


# ---------------------------------------------------------------------------
# In the graph: finish records the decision with the record
# ---------------------------------------------------------------------------
def file_decisions(db, document_id) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT d.outcome, d.decided_by, d.evidence, d.target_id, s.node"
            " FROM decisions d JOIN pipeline_steps s ON s.id = d.step_id"
            " WHERE d.document_id = %s AND d.kind = 'file'",
            (document_id,),
        )
        return cur.fetchall()


def audits(db, document_id) -> list[str]:
    with db.cursor() as cur:
        cur.execute(
            "SELECT action FROM audit_events WHERE target_id = %s ORDER BY id",
            (document_id,),
        )
        return [r[0] for r in cur.fetchall()]


def finish_output(db, run_id) -> dict:
    with db.cursor() as cur:
        cur.execute(
            "SELECT output FROM pipeline_steps WHERE run_id = %s AND node = 'finish'",
            (run_id,),
        )
        return cur.fetchone()[0]


def test_a_document_uploaded_into_its_case_is_the_owner_s_and_ends_as_before(
    db, document, model_client
):
    state = prescription(document, domain="medical")
    assert "placed" not in state  # every document of today's model
    model_client.replies[PRIMARY] = prescription_replies()

    final = pipeline_graph.run_document(state)

    assert final["end_state"] == "checks_passed"
    [(outcome, by, evidence, target, node)] = file_decisions(db, state["document_id"])
    assert (outcome, by, target, node) == ("folder", "user", None, "finish")
    assert evidence == {"entity": "patient", "source": "owner"}
    assert "document_filed" not in audits(db, state["document_id"])
    row = run_row(db, state["document_id"])
    assert finish_output(db, row["id"])["filing"]["outcome"] == "folder"


def test_a_document_filed_by_its_name_opens_a_folder_and_is_audited(
    db, document, model_client
):
    state = prescription(document, domain="medical") | {"placed": None}
    model_client.replies[PRIMARY] = prescription_replies()

    final = pipeline_graph.run_document(state)

    assert final["end_state"] == "checks_passed"
    assert "LC-32" not in {h.signal for h in final["signals"]}
    [(outcome, by, evidence, _, _)] = file_decisions(db, state["document_id"])
    assert (outcome, by) == ("new_folder", "rule")
    name = key("d02").patient.printed.name
    assert evidence["key_hash"] == filing.key_hash(PATIENT.match_key(name.text))
    assert evidence["name_at"]["page"] == name.citation.page
    assert "document_filed" in audits(db, state["document_id"])


def test_a_document_no_name_could_file_goes_to_review_with_lc32(
    db, document, model_client
):
    state = prescription(document, domain="medical") | {
        "placed": None, "expected_patient": None,
    }  # fmt: skip
    replies = prescription_replies()
    body = json.loads(replies[-1])
    body["patient"]["name"] = None
    replies[-1] = json.dumps(body)
    model_client.replies[PRIMARY] = replies

    final = pipeline_graph.run_document(state)

    assert "LC-32" in {h.signal for h in final["signals"]}
    assert final["end_state"] == "needs_review"
    [(outcome, by, _, _, _)] = file_decisions(db, state["document_id"])
    assert (outcome, by) == ("unassigned", "rule")


def test_a_document_of_no_pack_is_filed_nowhere(db, document, model_client):
    state = letter(document, domain="other")
    model_client.replies[PRIMARY] = routing_pages("r11")
    pipeline_graph.run_document(state)
    [(outcome, by, _, _, _)] = file_decisions(db, state["document_id"])
    assert (outcome, by) == ("other", "rule")


def test_the_decision_and_the_record_are_written_together(
    db, document, model_client, monkeypatch
):
    state = prescription(document, domain="medical")
    model_client.replies[PRIMARY] = prescription_replies()

    def broken(conn, decision: Decision, **_):
        raise RuntimeError("the decision could not be written")

    monkeypatch.setattr(store, "record_decision", broken)
    with pytest.raises(RuntimeError):
        pipeline_graph.run_document(state)

    with db.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM document_records WHERE document_id = %s",
            (state["document_id"],),
        )
        assert cur.fetchone()[0] == 0
    assert file_decisions(db, state["document_id"]) == []
