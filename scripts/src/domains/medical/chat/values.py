"""
find_values: one test's values across a patient's documents, each with its
own citation, so a question about a trend needs one call, not one read per
document.

It reads a set of documents (the patient's, chosen by the caller: the chat
passes the patient's finished documents, the MCP server those the API
lists), never a patient of its own choosing. The test is matched by code:
by its analyte when the unit table knows the name ("Hb" and "Haemoglobin"
are one), otherwise by the printed name as written, spacing, case and
punctuation aside. Vitals are matched by name too.

Every entry's `cite` names its document (document:<id>#p2:7-9), because the
entries come from several, and the entry gives the document's file name, so
an answer naming the file a value is in needs no other call (a live run
showed a model, given only ids, name the wrong file). The record is read as reviewed, with every
correction applied, as the other tools read it.
See docs/adr/0012-shared-tool-layer.md and
docs/adr/0017-questions-on-a-patients-records.md.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import Field

from domains.medical.derive.specimens import specimen
from domains.medical.derive.units import lookup_analyte, name_key
from tools.base import Tool, ToolInput, ToolOutput, ToolSource, cite
from tools.record import STATUS_DESCRIPTION, _status

# Most entries one call returns; a patient with more values of one test is
# told so (`more`): undated values are left out first, then the oldest.
MAX_VALUES = 40


@dataclass(frozen=True)
class PatientDocument:
    """One document of the patient, as find_values reads it."""

    document_id: str
    source: ToolSource
    name: str | None = None  # the file name it was uploaded as


class FindValuesInput(ToolInput):
    test: str = Field(
        min_length=1,
        max_length=80,
        description="The test or vital as printed or commonly named, e.g. "
        "Haemoglobin, HbA1c, Blood Pressure.",
    )


class ValueEntry(ToolOutput):
    document_id: str
    original_name: str | None = Field(
        description="The document's file name, as uploaded."
    )
    document_type: str
    document_date: str | None = Field(
        description="The document's date (report, else collection, else "
        "prescription date), or null when it prints none."
    )
    item_id: str
    test_name: str = Field(description="The name as printed on this document.")
    panel: str | None = Field(description="The panel it is printed under, if any.")
    specimen: str | None = Field(
        description="The specimen its panel names when it isn't blood (urine, "
        "saliva, CSF, ...), else null. Values of different specimens are "
        "different tests: never compare them as one trend."
    )
    value: str = Field(description="The value as printed (or as corrected).")
    unit: str | None
    reference_ranges: list[str] = Field(description="Ranges as printed, if any.")
    flag: str | None = Field(
        description="The flag printed beside the value, else the one code "
        "computed from the printed range (high, low, normal), else null."
    )
    status: str = Field(description=STATUS_DESCRIPTION)
    cited_lines: list[str] = Field(
        description="The transcription's text of the lines the citation points at."
    )
    cite: str


class FindValuesOutput(ToolOutput):
    test: str
    values: list[ValueEntry] = Field(
        description="Oldest document first; undated documents last."
    )
    documents_read: int
    more: bool = Field(description=f"True when more than {MAX_VALUES} matched.")

    def sizes(self) -> dict[str, int]:
        return {"values": len(self.values), "documents_read": self.documents_read}


def _matcher(test: str) -> Callable[[str | None, str], bool]:
    analyte = lookup_analyte(test)
    wanted = name_key(test)
    if analyte is not None:
        return lambda key, name: key == analyte.key or name_key(name) == wanted
    return lambda key, name: name_key(name) == wanted


def _lines(source: ToolSource, c) -> list[str]:
    page = source.page(c.page)
    if page is None or c.last_line > len(page.lines):
        return []
    return list(page.lines[c.first_line - 1 : c.last_line])


def _entries(doc: PatientDocument, matches) -> list[ValueEntry]:
    record = doc.source.record
    if record is None:
        return []
    when = record.document.derived.document_date
    out = []
    candidates: list[
        tuple[Any, str | None, str, str | None, str, Any, list, str | None]
    ] = []
    for o in record.observations:
        p = o.printed
        flag = p.flag_printed or (
            o.derived.flag_computed.value if o.derived.flag_computed else None
        )
        candidates.append(
            (o, o.derived.analyte, p.test_name, p.panel, p.value_text, p.unit,
             list(p.reference_ranges), flag)
        )  # fmt: skip
    for v in record.vitals:
        p = v.printed
        kind = v.derived.kind.value if v.derived.kind else None
        candidates.append((v, kind, p.name, None, p.value_text, p.unit, [], None))
    for item, key, name, panel, value, unit, ranges, flag in candidates:
        if not matches(key, name):
            continue
        c = item.printed.citation
        out.append(
            ValueEntry(
                document_id=doc.document_id,
                original_name=doc.name,
                document_type=record.document.type.value,
                document_date=when.isoformat() if when else None,
                item_id=item.id,
                test_name=name,
                panel=panel,
                specimen=specimen(panel),
                value=value,
                unit=unit,
                reference_ranges=ranges,
                flag=flag,
                status=_status(item, record),
                cited_lines=_lines(doc.source, c),
                cite=f"document:{doc.document_id}#"
                + cite(c.page, c.first_line, c.last_line),
            )
        )
    return out


def find_values(
    documents: Sequence[PatientDocument], args: FindValuesInput
) -> FindValuesOutput:
    matches = _matcher(args.test)
    found = [e for d in documents for e in _entries(d, matches)]
    dated = sorted(
        (e for e in found if e.document_date is not None),
        key=lambda e: e.document_date,
    )
    undated = [e for e in found if e.document_date is None]
    # The newest dated values are kept first, then undated ones fill what
    # room is left: undated values can't crowd out the dated ones a trend
    # or "the latest" is read from.
    kept = dated[-MAX_VALUES:]
    kept += undated[: MAX_VALUES - len(kept)]
    return FindValuesOutput(
        test=args.test,
        values=kept,  # oldest dated first, undated last
        documents_read=len(documents),
        more=len(kept) < len(found),
    )


# A Tool like the document tools, but its source is the patient's documents
# (a sequence of PatientDocument), not one document's ToolSource:
# tools.base.invoke() passes the source through unread, so the same call
# checking applies.
FIND_VALUES = Tool(
    name="find_values",
    description=(
        "Find one test's (or vital's) values across all of the patient's "
        "documents, oldest first: each value as printed, its unit, ranges and "
        "flag, the document's file name, type and date, the review status, the "
        "cited lines and its citation. Use it for questions about a trend or "
        "earlier values."
    ),
    input_model=FindValuesInput,
    output_model=FindValuesOutput,
    run=find_values,
)


# Tools whose source is the patient's documents (a sequence of
# PatientDocument), not one document.
PATIENT_TOOLS: dict[str, Tool] = {FIND_VALUES.name: FIND_VALUES}
