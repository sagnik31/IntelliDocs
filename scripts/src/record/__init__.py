"""
The core's record parts, which every domain pack's record is built from.
Each pack's own record and schemas live in its package (the medical
pack's in domains/medical/record/). See docs/adr/0018-domain-packs.md.

- common.py: verbatim text, citations, provenance, corrections
- pages.py: a document's pages as transcribed, which citations point into
"""

from record.common import SCHEMA_VERSION
from record.pages import PageTranscription

__all__ = ["SCHEMA_VERSION", "PageTranscription"]
