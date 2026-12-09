"""
The page of a document no pack reads (record/pages_only.py): its
transcription, every line numbered so a citation can point at it, and why
it isn't parsed. Built by code, every document value escaped. See
docs/adr/0007-pages-built-by-code.md.
"""

from views.html import esc, page

TEXT = {
    "title": "Document",
    "other": "This document is kept and transcribed. No pack reads it, so nothing "
    "in it is parsed or checked.",
    "undecided": "The domain of this document could not be decided. It is "
    "transcribed but not parsed until you choose its domain.",
    "page": "Page",
    "empty": "No line was read on this page.",
    "reasons": "Waiting for review",
}


def pages_html(record, *, reasons: list[str] = ()) -> str:
    """The document's page: a banner, the review reasons, each page's lines."""
    parts = [f"<h1>{esc(TEXT['title'])}</h1>"]
    parts.append(f'<p class="banner">{esc(TEXT[record.domain])}</p>')
    if reasons:
        items = "".join(f"<li>{esc(r)}</li>" for r in reasons)
        parts.append(
            f'<div class="review"><h3>{esc(TEXT["reasons"])}</h3>'
            f'<ul class="reasons">{items}</ul></div>'
        )
    for p in record.pages:
        parts.append(f"<h2>{esc(TEXT['page'])} {p.page}</h2>")
        if not p.lines:
            parts.append(f'<p class="muted">{esc(TEXT["empty"])}</p>')
            continue
        lines = "".join(
            f'<div><span class="muted">{n}</span> {esc(line)}</div>'
            for n, line in enumerate(p.lines, start=1)
        )
        parts.append(f'<div class="lines">{lines}</div>')
    return page(TEXT["title"], "\n".join(parts))
