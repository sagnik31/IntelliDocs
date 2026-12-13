"""
The print layout of the document page and the patient summary, built by
code like the pages themselves: the same page, with every value's source
(page and lines) and a header giving the app's version, the date printed
and each document's state in words. The print dialog saves it as a PDF;
an export holds it as a self-contained HTML file. No PDF library: the
print layout is the page the person checked.
See docs/adr/0015-patient-records-on-the-desktop.md (pages print with
their citations) and docs/adr/0007-pages-built-by-code.md.

The summary already cites every value (D1 p2:3-4) and lists its documents
in date order; its header adds each one's state now, numbered as the
summary numbers them, since a document may have been reviewed or signed
off after the summary was built.
"""

import re
from datetime import datetime

from domains.medical.record.document import DocumentRecord
from domains.medical.views.document import document_body
from views.html import esc, page

TEXT = {
    "printed": "Printed",
    "version": "IntelliDocs",
    "state": "State",
    "states": "Each document's state when printed",
    "sources": "Each value is followed by its source: the page and lines it "
    "was read from (p2:3-4 is page 2, lines 3 to 4).",
    "summary_sources": "Each value cites its document (D1, D2, ... as listed "
    "under Documents in date order), page and lines.",
    "not_advice": "A research demo, not a medical device. This printout is "
    "not medical advice.",
    "gone": "no longer in the app",
}

# A document's state in words, the same words as the app's pages.
STATE = {
    "verified": "verified by a person",
    "checks_passed": "passed every check, not read by a person",
    "needs_review": "awaiting review",
    "failed": "could not be read",
    "processing": "still being read",
    "stopped": "processing stopped, not read",
    "not_started": "not read yet",
}


def state_words(status: str) -> str:
    return STATE.get(status, status)


def _t(key: str) -> str:
    return esc(TEXT[key])


def _header(version: str, printed_at: datetime, rows: list[str], note: str) -> str:
    return (
        '<div class="print-header" data-section="print-header">'
        f"<p><strong>{_t('version')} {esc(version)}</strong> · "
        f"{_t('printed')} {esc(printed_at.strftime('%Y-%m-%d %H:%M'))}</p>"
        f'{"".join(rows)}<p class="muted">{_t(note)} {_t("not_advice")}</p></div>'
    )


def document_print_html(
    record: DocumentRecord,
    *,
    parsed: bool,
    status: str,
    version: str,
    printed_at: datetime,
) -> str:
    """One document's page in its print layout: values with their sources."""
    title, body = document_body(record, parsed=parsed, cite=True)
    state = f"<p>{_t('state')}: <strong>{esc(state_words(status))}</strong></p>"
    header = _header(version, printed_at, [state], "sources")
    return page(title, header + "\n" + body)


_TIMELINE_ROW = re.compile(r'<tr data-doc="D(\d+)" data-document-id="([^"]+)">')


def summary_print_html(
    summary_html: str,
    *,
    statuses: dict[str, str],
    version: str,
    printed_at: datetime,
) -> str:
    """
    The stored summary page (views/summary.py, which cites every value) in
    its print layout: the header goes first in its body. `statuses` holds
    the current status of each of the patient's live documents by id; a
    document the summary lists that isn't there was deleted since.
    """
    items = []
    for number, document_id in _TIMELINE_ROW.findall(summary_html):
        words = (
            state_words(statuses[document_id])
            if document_id in statuses
            else TEXT["gone"]
        )
        items.append(f"<li>D{esc(number)}: {esc(words)}</li>")
    rows = []
    if items:
        rows.append(f"<p>{_t('states')}:</p><ul>{''.join(items)}</ul>")
    header = _header(version, printed_at, rows, "summary_sources")
    if "<body>\n" not in summary_html:
        raise ValueError("not a page built by views.summary")
    return summary_html.replace("<body>\n", "<body>\n" + header + "\n", 1)
