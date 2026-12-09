"""
Every pack's types the pipeline graph's state holds (pipeline/state.py,
pipeline/parts.py), each as one type, so the core names no pack. A
checkpoint stores the state as plain data, and these unions are what read
it back into each pack's models: each lists every pack's model of its kind,
in the static registry's order (domains/__init__.py), then the core
stand-in's for documents no pack reads; a test checks it.
The two fields only one pack's run fills are named by that pack's type.
See docs/adr/0018-domain-packs.md.
"""

from domains.finance.record import InvoiceParse, InvoiceRecord, InvoiceType
from domains.finance.validators import InvoiceFinding, InvoicePeer
from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import (
    DocumentType,
    LabReportParse,
    PrescriptionParse,
)
from domains.medical.validators import Finding
from domains.medical.validators.patient import ExpectedPatient
from record.pages_only import PagesOnlyRecord, PagesOnlyType

AnyParse = LabReportParse | PrescriptionParse | InvoiceParse
AnyRecord = DocumentRecord | InvoiceRecord | PagesOnlyRecord
AnyFinding = Finding | InvoiceFinding
AnyDocType = DocumentType | InvoiceType | PagesOnlyType

# Who a medical document was uploaded for (the medical pack's patient match).
Expected = ExpectedPatient
# The case's other invoices (the invoice pack's duplicate check).
Peer = InvoicePeer
