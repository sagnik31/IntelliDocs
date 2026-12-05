"""
The medical pack's parse in parts (pipeline/parts.py): where a lab
report's or a prescription's pages are cut, and how the parts' parses are
merged back into one.

A page with more rows (results-table rows and medicine lines) than
MAX_ROWS_PER_PART fit is cut into parts between rows. A part that starts
inside a table is shown the lines it needs to read its rows: the nearest
heading above (the panel's name) and the table's header row and
separator, with their own line numbers, so citations still point at the
page.

Merging: the patient's and the document's printed details take each field
from the first part that has it (a page header repeats them), clinicians
are listed once each, and every list of items is the parts' lists in
order. A patient detail or a date two parts print differently is a header
conflict (LC-20). See docs/adr/0002-two-model-steps.md.
"""

import re
import unicodedata
from itertools import combinations

from domains.medical.derive.dates import parse_date
from domains.medical.record.printed import (
    DocumentType,
    LabReportParse,
    PrescriptionParse,
)
from domains.medical.validators.layout import medicine_line_numbers, results_table_rows
from domains.medical.validators.patient import names_match, read_age, read_sex
from domains.medical.validators.text import is_blank, is_heading
from pipeline.parts import ParsePart, cuts
from record.pages import PageTranscription

Parse = LabReportParse | PrescriptionParse

# Rows one parse call is given. Measured live (qwen3.5:4b, a 26-result
# lab report in one call): 5,084 output tokens, about 195 per result with
# the patient and document details and three remarks, so the 8,192-token
# cap is reached near 40 rows. 25 leaves room for wordier rows (long
# reference ranges) and a model that writes more per row.
MAX_ROWS_PER_PART = 25


def _rows(page: PageTranscription, doc_type: DocumentType) -> list[int]:
    """Line numbers of the page's rows: results-table rows or medicine lines."""
    if doc_type is DocumentType.LAB_REPORT:
        return results_table_rows(page.lines)
    return medicine_line_numbers(page.lines)


def plan(
    pages: list[PageTranscription],
    doc_type: DocumentType,
    max_rows: int | None = None,
) -> list[ParsePart]:
    """The parts a document is parsed in, in reading order."""
    max_rows = max_rows or MAX_ROWS_PER_PART
    parts: list[ParsePart] = []
    # A page with no lines (its transcription was cut off) has nothing to
    # parse; a document with no lines at all still gets its one call.
    with_lines = [p for p in pages if p.lines] or pages[:1]
    for page in with_lines:
        rows = _rows(page, doc_type)
        page_cuts = cuts(rows, max_rows)
        starts = [1] + [_start_of(page.lines, line) for line in page_cuts]
        ends = [s - 1 for s in starts[1:]] + [len(page.lines)]
        for start, end in zip(starts, ends):
            parts.append(
                ParsePart(
                    index=len(parts),
                    page=page.page,
                    first_line=start,
                    last_line=end,
                    context=_context(page.lines, start) if start > 1 else [],
                )
            )
    return parts


def _is_table_line(line: str) -> bool:
    return line.lstrip().startswith("|")


def _line(lines: list[str], n: int) -> str:
    """Line n (1-based), or "" outside the page."""
    return lines[n - 1] if 1 <= n <= len(lines) else ""


def _heading_above(lines: list[str], n: int) -> int | None:
    """The heading line just above line n, across blank lines only."""
    n -= 1
    while n >= 1 and is_blank(lines[n - 1]):
        n -= 1
    return n if n >= 1 and is_heading(lines[n - 1]) else None


def _table_top(lines: list[str], n: int) -> int:
    """The first line of the table that line n is in."""
    while n > 1 and _is_table_line(lines[n - 2]):
        n -= 1
    return n


def _start_of(lines: list[str], row: int) -> int:
    """
    Where a part that begins at `row` starts. At a table's first data row
    it starts at the table's header (and the heading above it), so it
    needs no context; in the middle of a table it starts at the row itself.
    """
    top = _table_top(lines, row)
    if top != row - 2:  # not the first row under a header and separator
        return row
    heading = _heading_above(lines, top)
    return heading if heading is not None else top


def _context(lines: list[str], start: int) -> list[int]:
    """The heading and table header a part starting at `start` needs, if any."""
    if not _is_table_line(_line(lines, start)):
        return []
    top = _table_top(lines, start)
    if top == start:
        return []
    context = [n for n in (top, top + 1) if n < start]
    heading = _heading_above(lines, top)
    return ([heading] if heading is not None else []) + context


# -------------------------------------------------------------------
# Merging the parts' parses
# -------------------------------------------------------------------
def _key(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def merge(parses: list[Parse]) -> Parse:
    """One parse from the parts' parses, in part order."""
    if not parses:
        raise ValueError("there are no parts to merge")
    first = parses[0]
    merged = first.model_copy(deep=True)
    for name in type(first.patient).model_fields:
        setattr(merged.patient, name, _first(parses, "patient", name))
    for name in type(first.details).model_fields:
        if name != "clinicians":
            setattr(merged.details, name, _first(parses, "details", name))
    seen, clinicians = set(), []
    for p in parses:
        for c in p.details.clinicians:
            if _key(c.text) not in seen:
                seen.add(_key(c.text))
                clinicians.append(c.model_copy(deep=True))
    merged.details.clinicians = clinicians
    for name in type(first).model_fields:
        if name in ("patient", "details"):
            continue
        setattr(
            merged,
            name,
            [item.model_copy(deep=True) for p in parses for item in getattr(p, name)],
        )
    return merged


# The details merge takes from the first part that prints them, and how two
# printings are compared: a name in its words (titles and initials aside), an
# ID without spaces or case, a date as the date it states, an age in years,
# a sex as M, F or O. Anything code can't read is compared as text.
def _same_name(a: str, b: str) -> bool:
    return names_match(a, b)


def _same_id(a: str, b: str) -> bool:
    return re.sub(r"\s+", "", a).casefold() == re.sub(r"\s+", "", b).casefold()


def _same_read(read):
    def same(a: str, b: str) -> bool:
        ra, rb = read(a), read(b)
        if ra is not None and rb is not None:
            return ra == rb
        return _key(a) == _key(b)

    return same


_COMPARED = {
    ("patient", "name"): _same_name,
    ("patient", "patient_id"): _same_id,
    ("patient", "date_of_birth"): _same_read(parse_date),
    ("patient", "age"): _same_read(read_age),
    ("patient", "sex"): _same_read(read_sex),
    ("details", "report_date"): _same_read(parse_date),
    ("details", "collection_date"): _same_read(parse_date),
    ("details", "prescription_date"): _same_read(parse_date),
}


def header_conflicts(parses: list[Parse]) -> list[dict]:
    """
    The patient details and document dates that two parts print
    differently, one {"field", "parts"} each ("patient.name", and the
    indexes of the parts that print it). The merge keeps the first part's,
    so without this a later page printed for another patient, or on another
    date, would vanish from the record; it raises LC-20 instead. No values:
    they are patient data. See docs/adr/0004-deterministic-checks-decide-routing.md.
    """
    conflicts = []
    for (holder, name), same in _COMPARED.items():
        printed = [
            (i, value.text)
            for i, p in enumerate(parses)
            if (value := getattr(getattr(p, holder), name, None)) is not None
        ]
        # Every pair: "A. Rao" matches both "Asha Rao" and "Amit Rao".
        if any(not same(a, b) for (_, a), (_, b) in combinations(printed, 2)):
            conflicts.append(
                {"field": f"{holder}.{name}", "parts": [i for i, _ in printed]}
            )
    return conflicts


def kept_conflicts(earlier: list[dict], parses: list[Parse]) -> list[dict]:
    """
    The conflicts of `parses`, and those of an earlier round that these
    parses don't settle. A conflict is settled only when every part that
    printed the detail still prints it, and they now agree: a round that
    leaves one of them out has read less, not better.
    """
    conflicts = header_conflicts(parses)
    for old in earlier:
        holder, name = old["field"].split(".")
        unsettled = [
            i
            for i in old["parts"]
            if i >= len(parses) or getattr(getattr(parses[i], holder), name) is None
        ]
        now = next((c for c in conflicts if c["field"] == old["field"]), None)
        if now is not None:
            # The field conflicts again, maybe between other parts: the
            # parts that printed it before and print nothing now are still
            # in it, since they have settled nothing.
            now["parts"] = sorted({*now["parts"], *unsettled})
        elif unsettled:
            conflicts.append(old)
    return conflicts


def _first(parses: list[Parse], holder: str, name: str):
    """A printed detail from the first part that has it."""
    for p in parses:
        value = getattr(getattr(p, holder), name)
        if value is not None:
            return value.model_copy(deep=True)
    return None
