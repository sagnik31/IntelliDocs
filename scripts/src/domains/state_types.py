"""
Every pack's types the pipeline graph's state holds (pipeline/state.py,
pipeline/parts.py), each as one type, so the core names no pack. A
checkpoint stores the state as plain data, and these unions are what read
it back into each pack's models: each lists every pack's model of its kind,
in the static registry's order (domains/__init__.py); a test checks it.
The two fields only one pack's run fills are named by that pack's type.
See docs/adr/0018-domain-packs.md.
"""

from domains.invoices.record import InvoiceParse, InvoiceRecord, InvoiceType
from domains.invoices.validators import InvoiceFinding, InvoicePeer
from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import (
    DocumentType,
    LabReportParse,
    PrescriptionParse,
)
from domains.medical.validators import Finding
from domains.medical.validators.patient import ExpectedPatient

AnyParse = LabReportParse | PrescriptionParse | InvoiceParse
AnyRecord = DocumentRecord | InvoiceRecord
AnyFinding = Finding | InvoiceFinding
AnyDocType = DocumentType | InvoiceType

# Who a medical document was uploaded for (the medical pack's patient match).
Expected = ExpectedPatient
# The case's other invoices (the invoice pack's duplicate check).
Peer = InvoicePeer
