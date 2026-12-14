"""
The invoice pack's chat: questions about one folder's invoices, answered
from the records only, by the chat core (chat/engine.py) with this pack's
scope, tools, prompt and refusal (chat/kit.py).

What is in reach is the folder fixed by the caller (the API passed its id
after checking the organisation): its live invoices whose run finished
(checks_passed, needs_review or verified) with a record, one copy of a
file uploaded twice. The others are counted, not read.

The tools are the shared document tools on one invoice (its items, its
lines), a list of the folder's invoices, and find_invoice_values, which
picks one amount (the total, the subtotal or a tax) across the folder by
vendor and date and adds them up. Every sum and count is worked out by
code from the derived amounts, never by the model, and is cited to every
line it was worked out from, so an answer may give it only by citing those
lines (tools/answers.py). spend_over_time groups one amount by month or
vendor over a date range, each group's sum worked out and cited the same
way. See docs/adr/0018-domain-packs.md.
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, ValidationError, create_model

import config
import tools as shared
from chat.calls import UUID_PATTERN, Called, parse_arguments, tool_error
from domains.finance.currency import currency, by_currency
from domains.finance.record import InvoiceRecord, InvoiceType
from domains.finance.review import reviewed_view
from tools import ToolSource
from tools.answers import citations_in, document_answer
from tools.record import with_item_example
from tools.base import ToolInput, _describe
from tools.base import cite as lines_cite

FINISHED = ("checks_passed", "needs_review", "verified")

TYPE_WORDS = {
    InvoiceType.TAX_INVOICE: "tax invoice",
    InvoiceType.RECEIPT: "receipt",
    InvoiceType.OTHER: "document",
}

REFUSAL = (
    "I only report what the invoices say, and can't give tax, legal or "
    "financial advice."
)

# A plain request for advice, refused by code before any model is asked,
# as the medical pack's advice rule does (domains/medical/chat/advice.py).
# Questions about what the invoices say ("Was GST charged?", "Which vendor
# charged IGST?") are left to the model.
_ADVICE = re.compile(
    r"\b(?:should\s+(?:i|we|you|they|he|she)\b"
    r"|do\s+you\s+(?:recommend|suggest|think|advise)\b"
    r"|what\s+do\s+you\s+(?:recommend|suggest|think|advise)\b"
    r"|in\s+your\s+(?:opinion|view)\b"
    r"|(?:can|could|may)\s+(?:i|we)\s+claim\b"
    r"|is\s+(?:it|this|that)\s+(?:deductible|legal|allowed)\b"
    r"|tax\s+advice\b)",
    re.IGNORECASE,
)


def asks_advice(question: str) -> bool:
    return _ADVICE.search(question) is not None


# -------------------------------------------------------------------
# The scope
# -------------------------------------------------------------------
@dataclass(frozen=True)
class InvoiceDocument:
    document_id: str
    name: str  # the uploaded file's name
    status: str
    record: InvoiceRecord

    @property
    def type(self) -> InvoiceType:
        return self.record.document.type

    @property
    def date(self) -> date | None:
        d = self.record.details
        return d.derived.invoice_date if d else None

    @property
    def vendor(self) -> str | None:
        v = self.record.vendor
        return v.printed.name.text if v and v.printed.name else None

    def describe(self) -> str:
        """'tax invoice, 12 Oct 2026', or 'undated receipt'."""
        kind = TYPE_WORDS.get(self.type, "document")
        if self.date is None:
            return f"undated {kind}"
        return f"{kind}, {self.date.day} {self.date:%b %Y}"

    def source(self) -> ToolSource:
        return ToolSource(pages=tuple(self.record.pages), record=self.record)


@dataclass(frozen=True)
class InvoiceScope:
    case_id: str
    documents: tuple[InvoiceDocument, ...]
    left_out: int
    open_document_id: str | None = None
    domain: str = "finance"

    def document(self, document_id: str | None) -> InvoiceDocument | None:
        if document_id is None:
            return None
        wanted = document_id.lower()
        return next((d for d in self.documents if d.document_id == wanted), None)

    @property
    def open_document(self) -> InvoiceDocument | None:
        return self.document(self.open_document_id)


# Picked documents of one organisation (chat/scope.py picked them).
_PICKED = """
SELECT d.id::text, d.original_name, COALESCE(i.status, 'not_started'), r.record,
       d.sha256
  FROM documents d
  LEFT JOIN insights i ON i.document_id = d.id
  LEFT JOIN document_records r ON r.document_id = d.id
 WHERE d.org_id = %(org)s AND d.id = ANY(%(ids)s::uuid[]) AND d.deleted_at IS NULL
 ORDER BY d.uploaded_at, d.id
"""


def scope_of(rows, case_id: str, open_document_id: str | None) -> InvoiceScope:
    """A scope from (id, name, status, record JSON, sha256) rows, oldest first."""
    documents, left_out, seen = [], 0, set()
    for doc_id, name, status, record, sha in rows:
        if sha is not None and sha in seen:
            continue  # a copy of a file already in reach
        if status in FINISHED and record is not None:
            if sha is not None:
                seen.add(sha)
            documents.append(
                InvoiceDocument(
                    doc_id.lower(),
                    name,
                    status,
                    reviewed_view(InvoiceRecord.model_validate(record)),
                )
            )
        else:
            left_out += 1
    return InvoiceScope(
        case_id=case_id,
        documents=tuple(documents),
        left_out=left_out,
        open_document_id=open_document_id.lower() if open_document_id else None,
    )


def load_documents(
    conn, owner_id: str, org_id: str, document_ids, open_document_id: str | None
) -> InvoiceScope:
    with conn.cursor() as cur:
        cur.execute(_PICKED, {"org": org_id, "ids": list(document_ids)})
        rows = cur.fetchall()
    return scope_of(rows, owner_id, open_document_id)


# -------------------------------------------------------------------
# The tools
# -------------------------------------------------------------------
LIST_INVOICES = "list_invoices"
FIND_INVOICE_VALUES = "find_invoice_values"
SPEND_OVER_TIME = "spend_over_time"
DOCUMENT_TOOLS = tuple(shared.TOOLS)
NAMES = (LIST_INVOICES, *DOCUMENT_TOOLS, FIND_INVOICE_VALUES, SPEND_OVER_TIME)

AMOUNTS = ("total", "subtotal", "cgst", "sgst", "igst", "cess")


class ListInvoicesInput(ToolInput):
    pass


class FindInvoiceValuesInput(ToolInput):
    amount: Literal["total", "subtotal", "cgst", "sgst", "igst", "cess"] = Field(
        description="Which amount of each invoice: the total payable, the "
        "subtotal before tax, or one tax (cgst, sgst, igst, cess)."
    )
    vendor: str | None = Field(
        default=None,
        max_length=100,
        description="Only invoices whose vendor's name contains this text.",
    )
    date_from: date | None = Field(
        default=None, description="Only invoices dated on or after this day."
    )
    date_to: date | None = Field(
        default=None, description="Only invoices dated on or before this day."
    )


class SpendOverTimeInput(ToolInput):
    amount: Literal["total", "subtotal", "cgst", "sgst", "igst", "cess"] = Field(
        default="total",
        description="Which amount of each invoice: the total payable (the "
        "default), the subtotal before tax, or one tax (cgst, sgst, igst, cess).",
    )
    group_by: Literal["month", "vendor"] = Field(
        description="Group the amounts by the month of the invoice date, or by vendor."
    )
    vendor: str | None = Field(
        default=None,
        max_length=100,
        description="Only invoices whose vendor's name contains this text.",
    )
    date_from: date | None = Field(
        default=None, description="Only invoices dated on or after this day."
    )
    date_to: date | None = Field(
        default=None, description="Only invoices dated on or before this day."
    )


def _document_input(tool: shared.Tool) -> type[ToolInput]:
    return create_model(
        "".join(p.title() for p in tool.name.split("_")) + "InvoiceChatInput",
        __base__=tool.input_model,
        document_id=(
            str | None,
            Field(
                default=None,
                pattern=UUID_PATTERN,
                description="An invoice's id, from list_invoices. Leave out "
                "for the invoice the question is asked on, if any.",
            ),
        ),
    )


INPUTS = {
    LIST_INVOICES: ListInvoicesInput,
    **{name: _document_input(t) for name, t in shared.TOOLS.items()},
    FIND_INVOICE_VALUES: FindInvoiceValuesInput,
    SPEND_OVER_TIME: SpendOverTimeInput,
}
# get_item's example ids for an invoice's record (the pack's item_example).
ITEM_EXAMPLE = "line-1 or line-2"
# A count is code's, as a sum is: the list tools send the model to the
# tools that work it out and cite each invoice counted.
COUNT_BY_CODE = (
    "Never count this list yourself: for how many invoices there are, use "
    "find_invoice_values or spend_over_time, whose count is worked out by code "
    "and cited to the line of each invoice counted."
)

DESCRIPTIONS = {
    LIST_INVOICES: (
        "List the folder's invoices and receipts that can be read: each one's "
        "id, type, date, vendor, invoice number, total, file name, review "
        "status, and whether it is the one the question is asked on. " + COUNT_BY_CODE
    ),
    **{
        name: t.description + " Give the invoice's id as document_id, or leave "
        "it out for the invoice the question is asked on."
        for name, t in shared.TOOLS.items()
    },
    FIND_INVOICE_VALUES: (
        "One amount (the total, the subtotal or a tax) of every invoice in the "
        "folder, optionally only a vendor's or a date range's, each with its "
        "invoice's id, file name, vendor and date, cited to the line it is "
        "printed on, with their sum and count worked out by "
        "code. The sum is cited to every line it was worked out from. These "
        "are the only amounts the invoices hold: the total, the subtotal and "
        "the taxes CGST, SGST, IGST and cess. Asked for any other amount, such "
        "as TDS deducted, a discount or a balance due, reply with the "
        "abstention, never with another amount in its place."
    ),
    SPEND_OVER_TIME: (
        "One amount (the total by default) of the folder's invoices, optionally "
        "only a vendor's or a date range's, grouped by month of the invoice "
        "date or by vendor, oldest month or largest vendor first. Each group's "
        "sum and count are worked out by code and cited to every line they "
        "were worked out from; an undated invoice is left out of the months "
        "and counted. The total is the sum and count of every amount read, "
        "undated ones included, worked out by code and cited to every line "
        "it adds: give it for the whole, never add the groups yourself. "
        "Documents that are neither a tax invoice nor a receipt are left out."
    ),
}


def specs() -> list[dict]:
    return with_item_example(_specs(), ITEM_EXAMPLE)


def _specs() -> list[dict]:
    out = []
    for name in NAMES:
        schema = INPUTS[name].model_json_schema()
        schema.pop("title", None)
        for prop in schema.get("properties", {}).values():
            prop.pop("title", None)
        out.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": DESCRIPTIONS[name],
                    "parameters": schema,
                },
            }
        )
    return out


def repeated(name: str) -> Called:
    return tool_error(
        name if name in INPUTS else "unknown",
        "repeated_call",
        "this call was already made for this question; its result is above."
        " Answer from it, call another tool, or reply with the abstention",
        "Reading",
    )


def call(scope: InvoiceScope, name: str, arguments: Any) -> Called:
    if name not in INPUTS:
        return tool_error(
            "unknown", "unknown_tool", "tools: " + ", ".join(NAMES), "Choosing a tool"
        )
    args = parse_arguments(arguments)
    if args is None:
        return tool_error(
            name, "malformed_arguments", "arguments are not a JSON object", "Reading"
        )
    try:
        parsed = INPUTS[name].model_validate(args)
    except ValidationError as e:
        return tool_error(name, "malformed_arguments", _describe(e), "Reading")
    if name == LIST_INVOICES:
        return _list_invoices(scope)
    if name == FIND_INVOICE_VALUES:
        return _find_values(scope, parsed)
    if name == SPEND_OVER_TIME:
        return _spend_over_time(scope, parsed)
    return _document_tool(scope, name, parsed)


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _currency_fields(code: str, explicit: bool) -> dict:
    return {"currency": code} if explicit or code != "INR" else {}


def _totals(rows: list[dict], key: str) -> dict:
    groups = by_currency(rows, lambda r: r.get("currency", "INR"))
    totals = [
        {
            **_currency_fields(code, "currency" in entries[0]),
            "sum": _money(sum(Decimal(r["amount"]) for r in entries)),
            "count": len(entries),
            "cite": " ".join(r["cite"] for r in entries),
        }
        for code, entries in groups.items()
    ]
    if len(totals) == 1:
        return {key: totals[0]}
    return {key + "s": totals} if totals else {}


def _amount_entry(
    doc: InvoiceDocument, which: str, explicit: bool = False
) -> dict | None:
    """One amount of an invoice, as derived, with the line it is printed on."""
    totals = doc.record.totals
    if totals is None:
        return None
    printed = getattr(totals.printed, which)
    derived = getattr(totals.derived, which)
    if printed is None or derived is None:
        return None
    c = printed.citation
    return {
        **_currency_fields(currency(doc.record), explicit),
        "amount": _money(derived),
        "printed": printed.text,
        "cite": f"document:{doc.document_id}#"
        + lines_cite(c.page, c.first_line, c.last_line),
    }


def _list_invoices(scope: InvoiceScope) -> Called:
    explicit = any(currency(d.record) != "INR" for d in scope.documents)
    entries = []
    for d in scope.documents:
        details = d.record.details
        number = details.printed.invoice_number if details else None
        entries.append(
            {
                "document_id": d.document_id,
                "type": d.type.value,
                "date": d.date.isoformat() if d.date else None,
                "vendor": d.vendor,
                "invoice_number": number.text if number else None,
                "total": _amount_entry(d, "total", explicit),
                "original_name": d.name,
                "status": d.status,
                "open": d.document_id == scope.open_document_id,
                "cite": f"document:{d.document_id}",
            }
        )
    result = {"documents": entries, "left_out": scope.left_out}
    structured = {
        "citations": [
            c
            for e in entries
            for c in (e["cite"], (e["total"] or {}).get("cite"))
            if c is not None
        ],
        "result": result,
    }
    return Called(
        LIST_INVOICES,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        "Listing the folder's invoices",
        documents_read=[e["document_id"] for e in entries],
    )


def _find_values(scope: InvoiceScope, parsed: FindInvoiceValuesInput) -> Called:
    vendor = parsed.vendor.casefold().strip() if parsed.vendor else None
    explicit = any(currency(d.record) != "INR" for d in scope.documents)
    values, unread = [], 0
    for d in scope.documents:
        if vendor and vendor not in (d.vendor or "").casefold():
            continue
        if parsed.date_from and (d.date is None or d.date < parsed.date_from):
            continue
        if parsed.date_to and (d.date is None or d.date > parsed.date_to):
            continue
        entry = _amount_entry(d, parsed.amount, explicit)
        if entry is None:
            unread += 1  # the amount isn't printed, or wasn't read as a number
            continue
        values.append(
            {
                "document_id": d.document_id,
                # The file's name, so a question that names the file can be
                # tied to its amount (as find_values names each value's).
                "original_name": d.name,
                "vendor": d.vendor,
                "date": d.date.isoformat() if d.date else None,
                **entry,
            }
        )
    result: dict = {"amount": parsed.amount, "values": values, "not_read": unread}
    result.update(_totals(values, "sum"))
    structured = {"citations": [v["cite"] for v in values], "result": result}
    return Called(
        FIND_INVOICE_VALUES,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        f"Adding up one amount across {len(scope.documents)} invoices",
        documents_read=[d.document_id for d in scope.documents],
    )


def _spend_over_time(scope: InvoiceScope, parsed: SpendOverTimeInput) -> Called:
    """
    One amount grouped by month or vendor, each group's sum worked out by
    code and cited to every line it used, as find_invoice_values's sum is,
    and the total of every amount read (an undated one in a month grouping
    too), so a whole is never added up from the groups by the model. Like
    find_invoice_values' sum, there is no total when nothing was read.
    """
    vendor = parsed.vendor.casefold().strip() if parsed.vendor else None
    explicit = any(currency(d.record) != "INR" for d in scope.documents)
    groups: dict[tuple[str, str], dict] = {}
    read: list[dict] = []  # every amount, for the total
    unread = undated = 0
    for d in scope.documents:
        if d.type is InvoiceType.OTHER:
            continue
        if vendor and vendor not in (d.vendor or "").casefold():
            continue
        if parsed.date_from and (d.date is None or d.date < parsed.date_from):
            continue
        if parsed.date_to and (d.date is None or d.date > parsed.date_to):
            continue
        entry = _amount_entry(d, parsed.amount, explicit)
        if entry is None:
            unread += 1
            continue
        read.append(entry)
        if parsed.group_by == "month":
            if d.date is None:
                undated += 1
                continue
            key = f"{d.date:%Y-%m}"
            label = {"month": key, "month_name": f"{d.date:%B %Y}"}
        else:
            name = " ".join((d.vendor or "").split())
            key = name.casefold()
            label = {"vendor": name or None}
        code = currency(d.record)
        group = groups.setdefault(
            (key, code), {**label, **_currency_fields(code, explicit), "amounts": []}
        )
        group["amounts"].append(entry)
    out = []
    for g in groups.values():
        amounts = g.pop("amounts")
        out.append({**g, **_totals(amounts, "total")["total"]})
    if parsed.group_by == "month":
        out.sort(key=lambda g: g["month"])
    else:
        out.sort(
            key=lambda g: (
                g.get("currency", "INR"),
                -Decimal(g["sum"]),
                g["vendor"] or "",
            )
        )
    result: dict = {
        "amount": parsed.amount,
        "group_by": parsed.group_by,
        "groups": out,
        "not_read": unread,
    }
    if parsed.group_by == "month":
        result["undated"] = undated
    result.update(_totals(read, "total"))
    structured = {
        # The groups' lines in their order, then any undated invoice's.
        "citations": list(
            dict.fromkeys(
                [c for g in out for c in g["cite"].split(" ")]
                + [r["cite"] for r in read]
            )
        ),
        "result": result,
    }
    return Called(
        SPEND_OVER_TIME,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        f"Adding up one amount by {parsed.group_by} across "
        f"{len(scope.documents)} invoices",
        documents_read=[d.document_id for d in scope.documents],
    )


def reading(doc: InvoiceDocument) -> str:
    kind = TYPE_WORDS.get(doc.type, "document")
    if doc.date is None:
        return f"Reading an undated {kind}"
    return f"Reading the {kind} of {doc.date.day} {doc.date:%b %Y}"


def _document_tool(scope: InvoiceScope, name: str, parsed) -> Called:
    wanted = parsed.document_id or scope.open_document_id
    if wanted is None:
        return tool_error(
            name,
            "malformed_arguments",
            "document_id: required here; list_invoices lists them",
            "Reading",
        )
    doc = scope.document(wanted)
    if doc is None:
        return tool_error(
            name,
            "not_found",
            "no readable invoice with that id; list_invoices lists them",
            "Reading",
        )
    progress = reading(doc)
    rest = parsed.model_dump(exclude={"document_id"}, exclude_unset=True)
    outcome = shared.invoke(shared.TOOLS, name, rest, doc.source())
    if not outcome.ok:
        return tool_error(name, outcome.error.kind, outcome.error.message, progress)
    structured = document_answer(
        name, doc.document_id, outcome.output.model_dump(mode="json")
    )
    return Called(
        name,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        progress,
        documents_read=[doc.document_id],
    )


# -------------------------------------------------------------------
# Chips
# -------------------------------------------------------------------
def _citations(printed) -> list:
    """Where a part's values were read: a line item's one citation, or each
    sourced value's of a party, the details or the totals."""
    if printed is None:
        return []
    if getattr(printed, "citation", None) is not None:
        return [printed.citation]
    values = (getattr(printed, name) for name in type(printed).model_fields)
    return [v.citation for v in values if getattr(v, "citation", None) is not None]


def _items_at(doc: InvoiceDocument, cite) -> list[tuple[str, object]]:
    """(part id, part) for each part with a value on the cited lines; the
    id is the one a review names (a line's id, "vendor", "totals", ...)."""
    if cite.page is None or cite.layer:
        return []
    return [
        (key, holder)
        for key, holder in doc.record.holders()
        if any(
            c.page == cite.page
            and c.first_line <= cite.last
            and cite.first <= c.last_line
            for c in _citations(getattr(holder, "printed", None))
        )
    ]


def review_state(doc: InvoiceDocument, holder) -> str:
    """As the medical chips say it (domains/medical/chat/citations.py)."""
    status = holder.provenance.status.value if holder and holder.provenance else None
    if status == "clinician_corrected" or (holder and holder.corrections):
        return "corrected"
    if status == "clinician_confirmed":
        return "confirmed"
    if status == "low_confidence":
        return "awaiting"
    if doc.status == "verified":
        return "signed_off"
    return "unread"


REVIEW_ORDER = ("awaiting", "unread", "signed_off", "confirmed", "corrected")


def chips(answer: str, scope: InvoiceScope) -> list[dict]:
    """One chip per distinct citation in the answer, in the order quoted."""
    out, seen = [], set()
    for cite in citations_in(answer):
        text = cite.text()
        if text in seen:
            continue
        seen.add(text)
        doc = scope.document(cite.target) if cite.kind == "document" else None
        if doc is None:
            continue
        parts = _items_at(doc, cite)
        states = [review_state(doc, h) for _, h in parts] or [review_state(doc, None)]
        review = min(states, key=REVIEW_ORDER.index)
        item_id = next(
            (key for (key, _), s in zip(parts, states, strict=False) if s == review),
            None,
        )
        other = (
            scope.open_document_id is not None
            and doc.document_id != scope.open_document_id
        )
        out.append(
            {
                "cite": text,
                "document_id": doc.document_id,
                "page": cite.page,
                "first_line": cite.first,
                "last_line": cite.last,
                "text_layer": cite.layer,
                "item_id": item_id,
                "review": review,
                "document": doc.describe(),
                "other_document": other,
            }
        )
    return out


# -------------------------------------------------------------------
# The pack's face for the chat core
# -------------------------------------------------------------------
class InvoiceChat:
    prompt_file = Path(config.RESOURCE_DIR) / "prompt" / "finance" / "chat_system.txt"
    # What a question over several vendors' or kinds of documents says
    # about this pack's (chat/mixed.py).
    mixed_section = (
        Path(config.RESOURCE_DIR) / "prompt" / "finance" / "chat_mixed_section.txt"
    )
    # The tools speak of "the folder's" invoices, which holds there too.
    mixed_descriptions: dict[str, str] = {}
    refusal = REFUSAL
    advice_words = (
        "tax, legal or financial advice, such as whether to pay, claim, dispute "
        "or contest an amount"
    )
    # Never sent: names_another below finds no one outside a folder.
    outside_words = (
        "someone whose records are not in this folder: only this folder's "
        "invoices are read here"
    )

    def load_documents(
        self, conn, owner_id, org_id, document_ids, open_document_id, others=()
    ):
        # A folder is not a person: `others` is not looked for (names_another).
        return load_documents(conn, owner_id, org_id, document_ids, open_document_id)

    def open_note(self, scope: InvoiceScope) -> str | None:
        doc = scope.open_document
        if scope.open_document_id is None:
            return None
        if doc is None:
            return (
                f"The question is asked on the page of invoice "
                f"{scope.open_document_id}, which can't be read yet. The "
                "folder's other invoices can be."
            )
        return (
            f"The question is asked on the page of invoice {doc.document_id} "
            f"({doc.describe()}). The document tools read it when you leave out "
            "document_id; the folder's other invoices can be read too."
        )

    def specs(self) -> list[dict]:
        return specs()

    def call(self, scope, name, arguments) -> Called:
        return call(scope, name, arguments)

    def repeated(self, name) -> Called:
        return repeated(name)

    def chips(self, answer, scope) -> list[dict]:
        return chips(answer, scope)

    def notes(self, answer, scope) -> list[str]:
        return []

    def asks_advice(self, question) -> bool:
        return asks_advice(question)

    def names_another(self, text, scope) -> bool:
        # A folder is not a person: no one's records are kept out of it by
        # name, so no name is looked for.
        return False


CHAT = InvoiceChat()
