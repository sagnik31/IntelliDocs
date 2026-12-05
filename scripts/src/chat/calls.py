"""
What every pack's chat tools share: a call's outcome (Called), the
arguments a model sent read as one JSON object, an error answer the model
is sent back, what makes two calls the same call, and the id pattern a
`document_id` argument must match. Each pack's tools (its kit's `call`)
build their answers from these. See docs/adr/0018-domain-packs.md.
"""

import json
from dataclasses import dataclass, field
from typing import Any

UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


@dataclass
class Called:
    """One call's outcome: the answer (or error) for the model, and for code."""

    tool: str  # the tool's name, or "unknown"
    ok: bool
    structured: dict | None  # {"citations", "result"} when ok
    for_model: str
    progress: str
    documents_read: list[str] = field(default_factory=list)


def tool_error(tool: str, kind: str, message: str, progress: str) -> Called:
    """A call that failed: the error's kind and message, as JSON for the model."""
    text = json.dumps({"error": kind, "message": message})
    return Called(tool, False, None, text, progress)


def parse_arguments(arguments: Any) -> dict | None:
    """A call's arguments as a dict, or None when they aren't a JSON object."""
    if isinstance(arguments, str):  # some models send JSON text
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            return None
    return dict(arguments) if isinstance(arguments, dict) else None


def call_key(name: str, arguments: Any) -> str:
    """What makes two calls the same call: the tool and its arguments (as
    parsed, key order aside; as sent, when they don't parse)."""
    args = parse_arguments(arguments)
    shown = repr(arguments) if args is None else json.dumps(args, sort_keys=True)
    return f"{name} {shown}"
