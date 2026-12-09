"""
The medical pack's case summary for the core's summary job: the patient
summary (build.py) as it always ran, behind the pack protocol's
CaseSummary (domains/base.py).
"""

from datetime import datetime

import psycopg

from domains.base import BuiltSummary
from domains.medical.summary import build
from domains.medical.views.print_layout import summary_print_html


class PatientSummary:
    prompt_file = build.OVERVIEW_PROMPT_FILE
    # Where the summaries are kept: one row per patient.
    table = "patient_summaries"
    key = "patient_id"
    owners = "patients"
    label = "patient summary"

    def identifiers(self, cur, owner_id: str) -> list[str]:
        return _summary_identifiers(cur, owner_id)

    def load_inputs(self, conn, owner_id: str) -> list:
        return build.load_inputs(conn, owner_id)

    def folder_identifiers(self, cur, folder_id: str) -> list[str]:
        return _summary_identifiers(cur, folder_id, _FOLDER_IDENTIFIERS)

    def load_folder_inputs(self, conn, folder_id: str) -> list:
        return build.load_inputs(conn, folder_id, by="folder_id")

    def build(self, inputs, *, now: datetime) -> BuiltSummary:
        result = build.build_summary(inputs, now=now)
        return BuiltSummary(
            html=result.html,
            overview=result.overview,
            documents=len(result.facts.documents),
            not_included=result.facts.not_included,
            awaiting=result.facts.awaiting,
        )

    def print_page(self, html: str, *, statuses, version, printed_at) -> str:
        return summary_print_html(
            html, statuses=statuses, version=version, printed_at=printed_at
        )


# The patient's identifiers, as registered and as printed on their
# documents, to mask a failure's message with before it is stored.
_SUMMARY_IDENTIFIERS = """
SELECT p.full_name, p.mrn, p.date_of_birth FROM patients p WHERE p.id = %(p)s
UNION ALL
SELECT r.record #>> '{patient,printed,name,text}',
       r.record #>> '{patient,printed,patient_id,text}',
       NULL
FROM document_records r JOIN documents d ON d.id = r.document_id
WHERE d.patient_id = %(p)s
"""


# The same for a patient's folder: its name and details, and what its
# documents print.
_FOLDER_IDENTIFIERS = """
SELECT f.name, f.mrn, f.date_of_birth FROM folders f WHERE f.id = %(p)s
UNION ALL
SELECT r.record #>> '{patient,printed,name,text}',
       r.record #>> '{patient,printed,patient_id,text}',
       NULL
FROM document_records r JOIN documents d ON d.id = r.document_id
WHERE d.folder_id = %(p)s
"""


def _summary_identifiers(
    cur, patient_id: str, sql: str = _SUMMARY_IDENTIFIERS
) -> list[str]:
    """
    The identifiers a summary failure is masked with: the patient's name,
    MRN and date of birth (in the formats documents print), and the name
    and ID printed on each of their documents. Empty if the lookup fails,
    leaving the pattern masking. See docs/adr/0008-patient-data-protection.md.
    """
    try:
        cur.execute(sql, {"p": patient_id})
        rows = cur.fetchall()
    except psycopg.Error:
        cur.connection.rollback()
        return []
    known: list[str] = []
    for name, mrn, dob in rows:
        known += [v for v in (name, mrn) if v]
        if dob is not None:
            known += [
                dob.isoformat(),
                dob.strftime("%d/%m/%Y"),
                dob.strftime("%d-%m-%Y"),
            ]
    return known


SUMMARY = PatientSummary()
