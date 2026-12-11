"""
Tools that read the record built from the parse: its items, what each
says, and the lines its citation points at.
"""

from collections.abc import Mapping
from typing import Any

from pydantic import Field

import domains
from record.common import ItemStatus
from tools.base import Tool, ToolError, ToolInput, ToolOutput, ToolSource, cite

# The kinds list_items' description names. The description is text the
# models were shown, so it keeps these words as recorded; each record's own
# kinds come from its pack (item_groups).
DESCRIBED_KINDS = (
    "lab_result",
    "medicine",
    "condition",
    "remark",
    "vital",
    "allergy",
    "procedure",
    "encounter",
    "imaging_finding",
)
# The field that names an item, per kind, for the list.
NAME_FIELDS = ("test_name", "name", "text", "finding", "kind", "description")


def _groups(record) -> Mapping[str, str]:
    """The record's item groups, with the kind each item is listed as."""
    return domains.of_loaded(record).item_groups


def _items(record):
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


def in_doubt(record) -> bool:
    """
    Whether every value of the record awaits review whatever its own checks
    found, by its pack's rule (in_doubt): for instance a document that may
    be about someone else. See docs/adr/0007-pages-built-by-code.md.
    """
    return record is not None and domains.of_loaded(record).in_doubt(record)


def _status(item, record=None) -> str:
    if in_doubt(record):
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


def _review(item, record=None) -> ItemReview:
    p = item.provenance
    last = (getattr(item, "corrections", None) or [None])[-1]
    reasons = list(p.low_confidence_reasons) if p is not None else []
    if in_doubt(record):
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
        description="Only items of this kind: " + ", ".join(DESCRIBED_KINDS) + ".",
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
# get_item's argument names example ids. The shared text (the MCP
# server's, over every pack's documents) names each pack's; a pack's chat
# and a repair of its record give the pack's own (item_example), so a model
# reading an invoice is not shown medical ids to ask for. A live finance
# repair asked for med-1 and obs-3 on invoices 11 times.
ITEM_EXAMPLES = "obs-3, med-1 or line-2"
# The most item ids a not-found error lists.
MAX_IDS_LISTED = 60


def item_id_description(example: str) -> str:
    return f"An item id, e.g. {example}."


def with_item_example(specs: list[dict], example: str) -> list[dict]:
    """Function specs with get_item's item_id described by `example`."""
    out = []
    for spec in specs:
        fn = spec["function"]
        props = fn.get("parameters", {}).get("properties", {})
        if fn["name"] != "get_item" or "item_id" not in props:
            out.append(spec)
            continue
        item_id = {**props["item_id"], "description": item_id_description(example)}
        parameters = {**fn["parameters"], "properties": {**props, "item_id": item_id}}
        out.append({**spec, "function": {**fn, "parameters": parameters}})
    return out


class GetItemInput(ToolInput):
    item_id: str = Field(
        min_length=1, max_length=40, description=item_id_description(ITEM_EXAMPLES)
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


def _not_found(record) -> str:
    """
    The not-found error, listing the record's item ids: a repair offers no
    list_items, so the ids are given here rather than pointing to it.
    """
    ids = [item.id for _, item in _items(record)]
    if not ids:
        return "no item with that id; the record has no items"
    listed = ", ".join(ids[:MAX_IDS_LISTED])
    more = len(ids) - MAX_IDS_LISTED
    return f"no item with that id; the record's item ids are: {listed}" + (
        f" and {more} more" if more > 0 else ""
    )


def _get_item(source: ToolSource, args: GetItemInput) -> GetItemOutput | ToolError:
    if source.record is None:
        return _no_record()
    found = next(
        ((k, i) for k, i in _items(source.record) if i.id == args.item_id), None
    )
    if found is None:
        return ToolError("not_found", _not_found(source.record))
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
