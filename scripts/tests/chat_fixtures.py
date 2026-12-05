"""Scopes for the chat's tests: synthetic CBC records of one patient."""

from datetime import date

from domains.medical.chat.scope import Scope, ScopeDocument
from domains.medical.record.document import DocumentRecord
from record_examples import cbc_record

PATIENT = "11111111-1111-4111-8111-111111111111"
OLD = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
NEW = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER_PATIENTS_DOC = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"


def record(document_id: str, when: date | None, hb: str = "10.4") -> DocumentRecord:
    data = cbc_record()
    data["document"]["document_id"] = document_id
    data["observations"][0]["printed"]["value_text"] = hb
    if when is None:
        data["document"]["derived"] = {"date_source": "undated"}
    else:
        data["document"].setdefault("derived", {}).update(
            report_date=when.isoformat(),
            document_date=when.isoformat(),
            date_source="report_date",
        )
    return DocumentRecord.model_validate(data)


def doc(document_id, when, hb="10.4", status="needs_review") -> ScopeDocument:
    return ScopeDocument(document_id, "cbc.pdf", status, record(document_id, when, hb))


def scope(open_document_id=None, left_out=0) -> Scope:
    return Scope(
        PATIENT,
        (doc(OLD, date(2026, 3, 1), "10.4"), doc(NEW, date(2026, 10, 12), "11.2")),
        left_out,
        open_document_id,
    )


def hb_line(document_id: str = NEW) -> str:
    """The citation of the haemoglobin item in the CBC record."""
    c = record(document_id, None).observations[0].printed.citation
    lines = (
        f"{c.first_line}"
        if c.last_line == c.first_line
        else f"{c.first_line}-{c.last_line}"
    )
    return f"document:{document_id}#p{c.page}:{lines}"
