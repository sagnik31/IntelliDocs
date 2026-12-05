"""
The tools the chat's model is offered, each limited to the patient's
finished documents (scope.py):

- list_documents: the documents in reach, the open one marked;
- the five document tools of tools/ (get_lines, search_transcription,
  get_text_layer, list_items, get_item), with a `document_id` that defaults
  to the open document on a document page;
- find_values: one test's values across the documents in reach.

The patient overview is not offered: it is model text, and citing it
isn't citing the record. No tool finds a patient or writes anything.
Answers have the MCP server's shape, {"citations": [...], "result": {...}},
built by the same code (tools/answers.py), so the answer check and the
evals read both alike. Each call also yields a progress line written by
code ("Reading the lab report of 12 Oct 2026") and the documents it read,
for the audit row. See docs/adr/0017-questions-on-a-patients-records.md.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import Field, ValidationError, create_model

import tools as shared
from chat.scope import TYPE_WORDS, Scope
from tools.answers import document_answer
from tools.base import ToolInput, _describe

UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
LIST_DOCUMENTS = "list_documents"
FIND_VALUES = "find_values"
DOCUMENT_TOOLS = tuple(shared.TOOLS)
NAMES = (LIST_DOCUMENTS, *DOCUMENT_TOOLS, FIND_VALUES)


class ListDocumentsInput(ToolInput):
    pass


def _document_input(tool: shared.Tool) -> type[ToolInput]:
    return create_model(
        "".join(p.title() for p in tool.name.split("_")) + "ChatInput",
        __base__=tool.input_model,
        document_id=(
            str | None,
            Field(
                default=None,
                pattern=UUID_PATTERN,
                description="A document's id, from list_documents. Leave out "
                "for the document the question is asked on, if any.",
            ),
        ),
    )


INPUTS = {
    LIST_DOCUMENTS: ListDocumentsInput,
    **{name: _document_input(t) for name, t in shared.TOOLS.items()},
    FIND_VALUES: shared.FIND_VALUES.input_model,
}
DESCRIPTIONS = {
    LIST_DOCUMENTS: (
        "List the patient's documents that can be read: each one's id, type, "
        "date, file name, review status, and whether it is the document the "
        "question is asked on."
    ),
    **{
        name: t.description + " Give the document's id as document_id, or leave "
        "it out for the document the question is asked on."
        for name, t in shared.TOOLS.items()
    },
    FIND_VALUES: shared.FIND_VALUES.description,
}


def specs() -> list[dict]:
    """The tools as Ollama's function specs, in a fixed order."""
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


@dataclass
class Called:
    """One call's outcome: the answer (or error) for the model, and for code."""

    tool: str  # the tool's name, or "unknown"
    ok: bool
    structured: dict | None  # {"citations", "result"} when ok
    for_model: str
    progress: str
    documents_read: list[str] = field(default_factory=list)


def _error(tool: str, kind: str, message: str, progress: str) -> Called:
    text = json.dumps({"error": kind, "message": message})
    return Called(tool, False, None, text, progress)


def _arguments(arguments: Any) -> dict | None:
    if isinstance(arguments, str):  # some models send JSON text
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    return dict(arguments) if isinstance(arguments, dict) else None


def call_key(name: str, arguments: Any) -> str:
    """What makes two calls the same call: the tool and its arguments (as
    parsed, key order aside; as sent, when they don't parse)."""
    args = _arguments(arguments)
    shown = repr(arguments) if args is None else json.dumps(args, sort_keys=True)
    return f"{name} {shown}"


def repeated(name: str) -> Called:
    """The answer to a call already made in this question: not run again.
    It is no read, so it grounds nothing (tools/answers.py)."""
    return _error(
        name if name in INPUTS else "unknown",
        "repeated_call",
        "this call was already made for this question; its result is above."
        " Answer from it, call another tool, or reply with the abstention",
        "Reading",
    )


def call(scope: Scope, name: str, arguments: Any) -> Called:
    """Check a model's call against the tool's schema and run it on `scope`."""
    if name not in INPUTS:
        return _error(
            "unknown", "unknown_tool", "tools: " + ", ".join(NAMES), "Choosing a tool"
        )
    args = _arguments(arguments)
    if args is None:
        return _error(
            name, "malformed_arguments", "arguments are not a JSON object", "Reading"
        )
    try:
        parsed = INPUTS[name].model_validate(args)
    except ValidationError as e:
        return _error(name, "malformed_arguments", _describe(e), "Reading")
    if name == LIST_DOCUMENTS:
        return _list_documents(scope)
    if name == FIND_VALUES:
        return _find_values(scope, parsed)
    return _document_tool(scope, name, parsed)


def _list_documents(scope: Scope) -> Called:
    entries = [
        {
            "document_id": d.document_id,
            "type": d.type.value,
            "date": d.date.isoformat() if d.date else None,
            "original_name": d.name,
            "status": d.status,
            "open": d.document_id == scope.open_document_id,
            "cite": f"document:{d.document_id}",
        }
        for d in scope.documents
    ]
    result = {"documents": entries, "left_out": scope.left_out}
    structured = {"citations": [e["cite"] for e in entries], "result": result}
    return Called(
        LIST_DOCUMENTS,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        "Listing the patient's documents",
        # Listing reads each document's details: audited like any read.
        documents_read=[e["document_id"] for e in entries],
    )


def _find_values(scope: Scope, parsed) -> Called:
    documents = scope.patient_documents()
    outcome = shared.invoke(
        shared.PATIENT_TOOLS, FIND_VALUES, parsed.model_dump(), documents
    )
    progress = f"Looking up one test across {len(documents)} documents"
    if not outcome.ok:
        return _error(FIND_VALUES, outcome.error.kind, outcome.error.message, progress)
    result = outcome.output.model_dump(mode="json")
    structured = {"citations": [v["cite"] for v in result["values"]], "result": result}
    return Called(
        FIND_VALUES,
        True,
        structured,
        json.dumps(structured, ensure_ascii=False),
        progress,
        documents_read=[d.document_id for d in scope.documents],
    )


def reading(doc) -> str:
    """'Reading the lab report of 12 Oct 2026', or 'Reading an undated prescription'."""
    kind = TYPE_WORDS.get(doc.type, "document")
    if doc.date is None:
        return f"Reading an undated {kind}"
    return f"Reading the {kind} of {doc.date.day} {doc.date:%b %Y}"


def _document_tool(scope: Scope, name: str, parsed) -> Called:
    wanted = parsed.document_id or scope.open_document_id
    if wanted is None:
        return _error(
            name,
            "malformed_arguments",
            "document_id: required here; list_documents lists them",
            "Reading",
        )
    doc = scope.document(wanted)
    if doc is None:
        return _error(
            name,
            "not_found",
            "no readable document with that id; list_documents lists them",
            "Reading",
        )
    progress = reading(doc)
    rest = parsed.model_dump(exclude={"document_id"}, exclude_unset=True)
    outcome = shared.invoke(shared.TOOLS, name, rest, doc.source())
    if not outcome.ok:
        return _error(name, outcome.error.kind, outcome.error.message, progress)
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
