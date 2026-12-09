"""
The record of a document no pack reads: a document routed *other*, and one
whose domain routing couldn't decide (`undecided`, or pages of different
domains, `mixed`) until a person chooses it. It holds the document's id,
its pages and their provenance; nothing is parsed or checked. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Its stored JSON names its domain (`other` or `undecided`), so a reader can
tell a document kept as other from one waiting for a person.
"""

from collections.abc import Iterator
from enum import Enum
from typing import Literal

from pydantic import model_validator

from record.common import Provenance, Strict
from record.pages import PageTranscription

SCHEMA_VERSION = 1
OTHER, UNDECIDED = "other", "undecided"


class PagesOnlyType(str, Enum):
    """The one type of a document no pack reads: kept, never parsed."""

    PAGES_ONLY = "pages_only"


class PagesOnlySource(Strict):
    document_id: str
    type: PagesOnlyType = PagesOnlyType.PAGES_ONLY
    page_count: int
    has_text_layer: bool
    uploaded_by: str | None = None
    # Marked with the document's signals (low confidence with reasons, or
    # validated), like every pack's document.
    provenance: Provenance | None = None


class PagesOnlyRecord(Strict):
    schema_version: int = SCHEMA_VERSION
    domain: Literal["other", "undecided"]
    document: PagesOnlySource
    pages: list[PageTranscription]

    @model_validator(mode="after")
    def _pages_numbered(self):
        if [p.page for p in self.pages] != list(range(1, len(self.pages) + 1)):
            raise ValueError("pages must be numbered 1..n in order")
        if len(self.pages) != self.document.page_count:
            raise ValueError("page_count and the pages differ")
        return self

    def items(self) -> Iterator:
        """No items: nothing is parsed."""
        return iter(())
