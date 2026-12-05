"""
Every pack's parse models, as one type: what a part's parse in the graph
state (pipeline.parts.PartResult) may be. A checkpoint stores a part's
parse as plain data, and this union is what reads it back into its pack's
model, so it must list every parse model of every pack in the static
registry (domains/__init__.py), in the registry's order; a test checks it.
See docs/adr/0018-domain-packs.md.
"""

from domains.invoices.record import InvoiceParse
from domains.medical.record.printed import LabReportParse, PrescriptionParse

AnyParse = LabReportParse | PrescriptionParse | InvoiceParse
