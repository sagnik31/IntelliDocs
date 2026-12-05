"""
The structured record of a medical document, and the schemas the model
fills in.

- printed.py: what the model reads (classify and parse outputs)
- document.py: the stored record, with values derived by code
- review.py: a clinician's corrections and confirmations, and the reviewed view
- schemas.py: JSON schema export (Ollama `format`, committed files)

The verbatim text, citations, provenance and pages every pack shares are
the core's (record/).
"""

from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import CLASSIFIER_LABELS, PARSE_MODELS, DocumentType
from record.common import SCHEMA_VERSION
from record.pages import PageTranscription

__all__ = [
    "CLASSIFIER_LABELS",
    "PARSE_MODELS",
    "SCHEMA_VERSION",
    "DocumentRecord",
    "DocumentType",
    "PageTranscription",
]
