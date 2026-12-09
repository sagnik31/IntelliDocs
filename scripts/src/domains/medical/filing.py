"""
Filing a medical document by its patient: the printed patient name and its
match key. The key reads a name as the patient-match check (LC-13) does,
with the same title list and tokeniser (validators/patient.py), so filing
and that check never disagree on what a name is. Word order is kept: a
reversed name files to a second folder until a person merges them. A name
of initials only, or one with an unreadable part, has no key and the
document goes to Unassigned.
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

from __future__ import annotations

from domains.medical.record.document import DocumentRecord
from domains.medical.validators.patient import name_tokens
from pipeline.signals import UNREADABLE
from record.common import PrintedText


class PatientFiling:
    entity = "patient"
    # "For patient X" at upload places the document in that patient's folder;
    # the patient-match check (LC-13) still compares the printed patient.
    takes_hint = True

    def printed_name(self, record: DocumentRecord) -> PrintedText | None:
        patient = record.patient
        return patient.printed.name if patient is not None else None

    def match_key(self, name: str) -> str | None:
        if UNREADABLE in name.lower():
            return None
        tokens = name_tokens(name)
        if not tokens or all(len(t) == 1 for t in tokens):
            return None
        return " ".join(tokens)


FILING = PatientFiling()
