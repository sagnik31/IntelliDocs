"""
What a question can read: the patient's finished documents, and how many
of their documents were left out.

Finished means the run ended checks_passed, needs_review or verified, the
document isn't deleted and it has a record; the summary's loader decides
the same (summary/build.py, load_inputs), one copy of a file uploaded
twice, the record as a clinician left it. Documents still processing,
failed or never started are counted, not read. The patient is fixed by the
caller (the API passed the id after checking the organisation); nothing
here finds a patient.

The scope also holds the full names of the organisation's other patients
(not deleted), for the other-patient rule (domains/medical/chat/names.py) and nothing else:
they are compared in memory and never reach the model, a log or a row.
See docs/adr/0017-questions-on-a-patients-records.md.
"""

from typing import ClassVar
from dataclasses import dataclass, field
from datetime import date

from domains.medical.chat.names import others_of
from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import DocumentType
from domains.medical.chat.values import PatientDocument
from tools import ToolSource

FINISHED = ("checks_passed", "needs_review", "verified")

TYPE_WORDS = {
    DocumentType.LAB_REPORT: "lab report",
    DocumentType.PRESCRIPTION: "prescription",
    DocumentType.DISCHARGE_SUMMARY: "discharge summary",
    DocumentType.IMAGING_REPORT: "imaging report",
    DocumentType.OTHER: "document",
}


@dataclass(frozen=True)
class ScopeDocument:
    document_id: str
    name: str  # the uploaded file's name
    status: str  # checks_passed, needs_review or verified
    record: DocumentRecord

    @property
    def type(self) -> DocumentType:
        return self.record.document.type

    @property
    def date(self) -> date | None:
        return self.record.document.derived.document_date

    def describe(self) -> str:
        """'lab report, 12 Oct 2026', or 'undated prescription'."""
        kind = TYPE_WORDS.get(self.type, "document")
        if self.date is None:
            return f"undated {kind}"
        return f"{kind}, {self.date.day} {self.date:%b %Y}"

    def source(self) -> ToolSource:
        return ToolSource(pages=tuple(self.record.pages), record=self.record)


@dataclass(frozen=True)
class Scope:
    # The pack whose chat answers over this scope (chat/kit.py's kit_of).
    domain: ClassVar[str] = "medical"
    patient_id: str
    documents: tuple[ScopeDocument, ...]
    left_out: int
    open_document_id: str | None = None
    # Other patients' full names, for domains/medical/chat/names.py only; never sent anywhere.
    other_patients: tuple[str, ...] = field(default=(), repr=False)

    def document(self, document_id: str | None) -> ScopeDocument | None:
        if document_id is None:
            return None
        wanted = document_id.lower()
        return next((d for d in self.documents if d.document_id == wanted), None)

    @property
    def open_document(self) -> ScopeDocument | None:
        return self.document(self.open_document_id)

    def patient_documents(self) -> list[PatientDocument]:
        return [PatientDocument(d.document_id, d.source()) for d in self.documents]


def scope_of(
    inputs,
    patient_id: str,
    open_document_id: str | None,
    other_patients: tuple[str, ...] = (),
) -> Scope:
    """A Scope from the summary loader's rows (summary.build.SummaryInput)."""
    documents, left_out = [], 0
    for row in inputs:
        if row.status in FINISHED and row.record is not None:
            documents.append(
                ScopeDocument(row.document_id.lower(), row.name, row.status, row.record)
            )
        else:
            left_out += 1
    return Scope(
        patient_id=patient_id,
        documents=tuple(documents),
        left_out=left_out,
        open_document_id=open_document_id.lower() if open_document_id else None,
        other_patients=other_patients,
    )


# The other patients of the patient's own organisation, by the patient's
# row: the organisation is never taken from the caller.
OTHER_PATIENTS = """
SELECT me.full_name AS own, other.full_name AS other
  FROM patients me
  LEFT JOIN patients other
    ON other.org_id = me.org_id AND other.id <> me.id AND other.deleted_at IS NULL
 WHERE me.id = %(patient)s
"""


def other_patients(conn, patient_id: str) -> tuple[str, ...]:
    """The names the other-patient rule checks for on this patient's page."""
    with conn.cursor() as cur:
        cur.execute(OTHER_PATIENTS, {"patient": patient_id})
        rows = cur.fetchall()
    if not rows:
        return ()
    own = rows[0][0]
    return others_of(own, [r[1] for r in rows if r[1]])


def load_scope(conn, patient_id: str, open_document_id: str | None) -> Scope:
    from domains.medical.summary.build import load_inputs

    return scope_of(
        load_inputs(conn, patient_id),
        patient_id,
        open_document_id,
        other_patients(conn, patient_id),
    )
