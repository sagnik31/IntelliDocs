"""
A document's pages as the vision model transcribed them: what every
citation points into, in every domain pack. See
docs/adr/0002-two-model-steps.md.
"""

from pydantic import Field

from record.common import Strict


class PageTranscription(Strict):
    """
    One page as transcribed by the vision model, split into lines. Line n
    is lines[n - 1]; every citation points into these lines.
    """

    page: int = Field(ge=1)
    lines: list[str]
    text_layer: str | None = Field(
        default=None, description="The PDF's own text for this page, when it has one."
    )

    def numbered_text(self) -> str:
        """The page as the parse step sees it: each line prefixed with its number."""
        return "\n".join(f"{n}| {line}" for n, line in enumerate(self.lines, start=1))

    def quote(self, first_line: int, last_line: int) -> str:
        """The text of lines first_line..last_line (1-based, inclusive)."""
        if not 1 <= first_line <= last_line <= len(self.lines):
            raise IndexError(
                f"lines {first_line}-{last_line} are not on page {self.page} "
                f"({len(self.lines)} lines)"
            )
        return "\n".join(self.lines[first_line - 1 : last_line])


def numbered_document(pages: list[PageTranscription]) -> str:
    """Every page's numbered text, under a page heading."""
    return "\n\n".join(f"=== Page {p.page} ===\n{p.numbered_text()}" for p in pages)
