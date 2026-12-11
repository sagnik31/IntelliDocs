"""
find_values (domains/medical/chat/values.py): one test's values across a patient's
documents, matched by code, oldest first, each citing its own document.
"""

from datetime import date

from domains.medical.record.document import DocumentRecord
from record_examples import cbc_record
from domains.medical.chat.values import MAX_VALUES, PATIENT_TOOLS, PatientDocument
from tools import ToolSource, invoke

OLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NEW = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
UNDATED = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


def _doc(document_id: str, when: date | None, hb: str = "10.4") -> PatientDocument:
    data = cbc_record()
    data["document"]["document_id"] = document_id
    data["observations"][0]["printed"]["value_text"] = hb
    derived = data["document"].setdefault("derived", {})
    if when is None:
        data["document"]["derived"] = {"date_source": "undated"}
    else:
        derived.update(
            report_date=when.isoformat(),
            document_date=when.isoformat(),
            date_source="report_date",
        )
    record = DocumentRecord.model_validate(data)
    return PatientDocument(document_id, ToolSource(tuple(record.pages), record))


def call(documents, **args):
    return invoke(PATIENT_TOOLS, "find_values", args, documents)


def test_values_come_oldest_first_undated_last_each_citing_its_document():
    docs = [
        _doc(UNDATED, None, "9.9"),
        _doc(NEW, date(2025, 6, 1), "11.0"),
        _doc(OLD, date(2025, 1, 1), "10.4"),
    ]
    out = call(docs, test="Haemoglobin").output
    assert [v.value for v in out.values] == ["10.4", "11.0", "9.9"]
    assert [v.document_id for v in out.values] == [OLD, NEW, UNDATED]
    assert out.values[0].cite.startswith(f"document:{OLD}#p")
    assert out.values[0].cited_lines and out.values[0].document_date == "2025-01-01"
    assert out.documents_read == 3 and not out.more


def test_another_name_of_the_same_analyte_matches():
    out = call([_doc(OLD, date(2025, 1, 1))], test="Hb").output
    assert [v.test_name for v in out.values] == ["Haemoglobin"]


def test_a_test_none_of_the_documents_holds_finds_nothing():
    out = call([_doc(OLD, date(2025, 1, 1))], test="HbA1c").output
    assert out.values == []


def test_no_documents_reads_none():
    out = call([], test="Haemoglobin").output
    assert out.values == [] and out.documents_read == 0


def test_a_malformed_call_is_an_error_not_a_raise():
    assert call([], test="").error.kind == "malformed_arguments"
    assert call([], test="Hb", patient="x").error.kind == "malformed_arguments"


def test_at_most_max_values_are_returned_the_newest_kept():
    docs = [_doc(f"{i:08d}-0000-4000-8000-000000000000", date(2020, 1, 1 + i % 28))
            for i in range(MAX_VALUES + 3)]  # fmt: skip
    out = call(docs, test="Haemoglobin").output
    assert len(out.values) == MAX_VALUES and out.more


def test_undated_values_never_crowd_out_a_dated_one():
    dated = _doc(OLD, date(2025, 1, 1), "10.4")
    undated = [_doc(f"{i:08d}-0000-4000-8000-000000000000", None, "9.9")
               for i in range(MAX_VALUES)]  # fmt: skip
    out = call([*undated, dated], test="Haemoglobin").output
    assert out.values[0].document_id == OLD
    assert len(out.values) == MAX_VALUES and out.more
    assert all(v.document_date is None for v in out.values[1:])


def test_each_value_carries_its_panel_and_specimen():
    serum = _doc(OLD, date(2025, 1, 1), "10.4")
    saliva = _doc(NEW, date(2025, 6, 1), "11.0")
    obs = saliva.source.record.observations[0]
    obs.printed.panel = "Saliva Profile"
    out = call([serum, saliva], test="Haemoglobin").output
    assert [v.specimen for v in out.values] == [None, "saliva"]
    assert out.values[1].panel == "Saliva Profile"


def test_each_value_names_its_documents_file():
    # A live mixed-chat answer named the wrong file for a value: find_values
    # gave only the document's id, so the model guessed the name.
    named = _doc(OLD, date(2025, 1, 1))
    named = PatientDocument(named.document_id, named.source, "d13_lab_report.pdf")
    out = call([named, _doc(NEW, date(2025, 6, 1))], test="Haemoglobin").output
    assert [v.original_name for v in out.values] == ["d13_lab_report.pdf", None]
