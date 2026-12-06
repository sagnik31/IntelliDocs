"""
The parse in parts: a document is parsed one part at a time, and the parts'
replies are merged in code into the one parse the record is built from.

A model's reply has a size ceiling (its output cap), and a parse reply
grows with every value it holds: a whole multi-page document in one call
can run out of room and come back cut off. So the case's pack plans the
parts (its plan_parts: for the medical pack, each page, cut between rows
when it holds too many) and merges their parses (its merge_parts), and
code here keeps what every pack shares: a part, a part's result in the
graph state, where a page's rows are cut evenly, and the numbered lines a
part's call reads. Merging is code's job, as item ids and remark links
already are. See docs/adr/0002-two-model-steps.md and
docs/adr/0018-domain-packs.md.
"""

import math

from pydantic import Field

from domains.state_types import AnyParse
from record.common import Provenance, Strict
from record.pages import PageTranscription


class ParsePart(Strict):
    """Lines of one page that one parse call reads."""

    index: int = Field(ge=0)
    page: int = Field(ge=1)
    first_line: int = Field(ge=1)
    last_line: int = Field(ge=0)  # 0 for a page with no lines
    # Lines above the part, shown so its rows can be read: the panel's
    # heading and the table's header row and separator.
    context: list[int] = []

    def holds(self, page: int, line: int) -> bool:
        return page == self.page and self.first_line <= line <= self.last_line


class PartResult(Strict):
    """One part's latest parse reply, as the graph state keeps it."""

    index: int = Field(ge=0)
    # The reply as the model wrote it (None if it was cut off), which a
    # repair shows the model again.
    reply: str | None = None
    # Any pack's parse model (domains/state_types.py).
    parse: AnyParse | None = None
    # Why the reply was refused (not JSON, off the schema, cut off).
    error: str | None = None
    # What produced the parse: its items are stamped with it.
    provenance: Provenance | None = None
    model_role: str | None = None
    # A call's prompt may have been cut to fit the context window.
    truncated: bool = False


def cuts(rows: list[int], max_rows: int) -> list[int]:
    """The rows a page's later parts start at: even shares of max_rows or fewer."""
    if len(rows) <= max_rows:
        return []
    n = math.ceil(len(rows) / max_rows)
    size = math.ceil(len(rows) / n)
    return [rows[k * size] for k in range(1, n)]


def part_text(pages: list[PageTranscription], part: ParsePart) -> str:
    """The numbered lines a part's parse call reads, under its page heading."""
    page = pages[part.page - 1]
    shown = [*part.context, *range(part.first_line, part.last_line + 1)]
    body = "\n".join(f"{n}| {page.lines[n - 1]}" for n in shown)
    return f"=== Page {page.page} ===\n{body}"
