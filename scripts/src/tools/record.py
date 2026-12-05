"""
Tools that read the record built from the parse: its items, what each
says, and the lines its citation points at.
"""

from typing import Any

from pydantic import Field

from record.common import ItemStatus
from domains.medical.record.document import DocumentRecord
from domains.medical.record.review import signal_ids
from tools.base import Tool, ToolError, ToolInput, ToolOutput, ToolSource, cite

# The record's item groups, with the kind each item is listed as.
GROUPS = {
    "observations": "lab_result",
    "medications": "medicine",
    "conditions": "condition",
    "remarks": "remark",
    "vitals": "vital",
    "allergies": "allergy",
    "procedures": "procedure",
    "encounters": "encounter",
    "imaging_findings": "imaging_finding",
}
# An invoice record's item group (domains/invoices/record.py). The tools'
# descriptions keep the medical kinds, as the models were shown them.
INVOICE_GROUPS = {"line_items": "line_item"}
# The field that names an item, per kind, for the list.
NAME_FIELDS = ("test_name", "name", "text", "finding", "kind", "description")


def _groups(record) -> dict[str, str]:
    return INVOICE_GROUPS if getattr(record, "domain", None) == "invoices" else GROUPS


def _items(record: DocumentRecord):
    for group, kind in _groups(record).items():
        for item in getattr(record, group):
            yield kind, item


def _name(printed) -> str | None:
    for name in NAME_FIELDS:
        value = getattr(printed, name, None)
        if isinstance(value, str) and value:
            return value
    return None


STATUS_DESCRIPTION = (
    "Where the item stands in review: validated (passed every check), "
    "low_confidence (flagged; a clinician has not checked it yet, so it may be "
    "wrong), clinician_confirmed, clinician_corrected, or extracted (not "
    "checked yet)."
)


def wrong_patient(record) -> bool:
    """
    Whether the document awaits review because it may be another
    patient's: printed for another patient (LC-13), or its pages print
    different patient details or dates (LC-20), not yet resolved by a
    clinician. Every value in it then awaits review, whatever its own
    checks found, as in the patient summary (summary.facts.IN_DOUBT).
    See docs/adr/0007-pages-built-by-code.md.
    """
    p = record.document.provenance if record is not None else None
    return (
        p is not None
        and p.status is ItemStatus.LOW_CONFIDENCE
        and bool({"LC-13", "LC-20"} & set(signal_ids(p.low_confidence_reasons)))
    )


def _status(item, record: DocumentRecord | None = None) -> str:
    if wrong_patient(record):
        return ItemStatus.LOW_CONFIDENCE.value
    p = item.provenance
    return p.status.value if p is not None else "extracted"


class LastCorrection(ToolOutput):
    field: str
    original: str | None = Field(description="What was read before, as printed.")
    corrected: str
    clinician: str
    at: str


class ItemReview(ToolOutput):
    status: str = Field(description=STATUS_DESCRIPTION)
    reasons: list[str] = Field(
        description="Why the checks flagged it for a clinician, if they did."
    )
    last_correction: LastCorrection | None = Field(
        description="The latest value a clinician entered. The item shows the "
        "corrected value; its citation and cited lines still show what the "
        "document printed."
    )


def _review(item, record: DocumentRecord | None = None) -> ItemReview:
    p = item.provenance
    last = (getattr(item, "corrections", None) or [None])[-1]
    reasons = list(p.low_confidence_reasons) if p is not None else []
    if wrong_patient(record):
        reasons += [
            r
            for r in record.document.provenance.low_confidence_reasons
            if r not in reasons
        ]
    return ItemReview(
        status=_status(item, record),
        reasons=reasons,
        last_correction=(
            LastCorrection(
                field=last.field,
                original=last.original,
                corrected=last.corrected,
                clinician=last.clinician,
                at=last.at.isoformat(),
            )
            if last is not None
            else None
        ),
    )


def _no_record() -> ToolError:
    return ToolError("not_found", "there is no record: the document has no parse yet")


# -------------------------------------------------------------------
# list_items
# -------------------------------------------------------------------
class ListItemsInput(ToolInput):
    kind: str | None = Field(
        default=None,
        description="Only items of this kind: " + ", ".join(GROUPS.values()) + ".",
    )


class ItemSummary(ToolOutput):
    item_id: str
    kind: str
    name: str | None
    status: str = Field(description=STATUS_DESCRIPTION)
    cite: str


class ListItemsOutput(ToolOutput):
    items: list[ItemSummary]

    def sizes(self) -> dict[str, int]:
        return {"items": len(self.items)}


def _list_items(
    source: ToolSource, args: ListItemsInput
) -> ListItemsOutput | ToolError:
    if source.record is None:
        return _no_record()
    kinds = _groups(source.record).values()
    if args.kind is not None and args.kind not in kinds:
        return ToolError("malformed_arguments", "kind: not one of " + ", ".join(kinds))
    items = []
    for kind, item in _items(source.record):
        if args.kind not in (None, kind):
            continue
        c = item.printed.citation
        items.append(
            ItemSummary(
                item_id=item.id,
                kind=kind,
                name=_name(item.printed),
                status=_status(item, source.record),
                cite=cite(c.page, c.first_line, c.last_line),
            )
        )
    return ListItemsOutput(items=items)


LIST_ITEMS = Tool(
    name="list_items",
    description=(
        "List the items of the document's record (lab results, medicines, "
        "conditions, remarks, ...): each item's id, kind, name, review status "
        "and where it is cited."
    ),
    input_model=ListItemsInput,
    output_model=ListItemsOutput,
    run=_list_items,
)


# -------------------------------------------------------------------
# get_item
# -------------------------------------------------------------------
class GetItemInput(ToolInput):
    item_id: str = Field(
        min_length=1, max_length=40, description="An item id, e.g. obs-3 or med-1."
    )


class GetItemOutput(ToolOutput):
    item_id: str
    kind: str
    printed: dict[str, Any] = Field(description="The item as parsed, as printed.")
    derived: dict[str, Any] | None = Field(
        description="What code worked out from it (numbers, flags), if anything."
    )
    cited_lines: list[str] = Field(
        description="The transcription's text of the lines the citation points at."
    )
    review: ItemReview
    cite: str

    def sizes(self) -> dict[str, int]:
        return {"lines_returned": len(self.cited_lines)}


def _get_item(source: ToolSource, args: GetItemInput) -> GetItemOutput | ToolError:
    if source.record is None:
        return _no_record()
    found = next(
        ((k, i) for k, i in _items(source.record) if i.id == args.item_id), None
    )
    if found is None:
        return ToolError("not_found", "no item with that id; list_items lists them")
    kind, item = found
    c = item.printed.citation
    page = source.page(c.page)
    lines = (
        page.lines[c.first_line - 1 : c.last_line]
        if page is not None and c.last_line <= len(page.lines)
        else []
    )
    derived = getattr(item, "derived", None)
    return GetItemOutput(
        item_id=item.id,
        kind=kind,
        printed=item.printed.model_dump(mode="json"),
        derived=derived.model_dump(mode="json", exclude_none=True) if derived else None,
        cited_lines=lines,
        review=_review(item, source.record),
        cite=cite(c.page, c.first_line, c.last_line),
    )


GET_ITEM = Tool(
    name="get_item",
    description=(
        "Return one item of the record by its id: the item as parsed, what "
        "code derived from it, the transcription's text of the lines its "
        "citation points at, so the two can be compared, and where it stands "
        "in review (why it was flagged, and a clinician's latest correction)."
    ),
    input_model=GetItemInput,
    output_model=GetItemOutput,
    run=_get_item,
)
