"""
The MCP server's shell, shared by the core and every pack's server tools:
a tool's shape (ServerTool), its answer ({"citations": [...], "result":
{...}}) and its errors, and what a pack offers the server (McpTools).
See docs/adr/0012-shared-tool-layer.md.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError, create_model

from intellidocs_mcp.api import ApiClient, ApiError

# What a tool's run can raise besides ApiError: the API unreachable or its
# answer unreadable (not JSON, or a record that doesn't fit the schema).
# Each is answered as "unavailable", and logged by type only.
UNAVAILABLE = (httpx.HTTPError, ValidationError, ValueError, KeyError, TypeError)

UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
# What every folder_id field says it takes. In the MCP client evals most
# first calls passed the folder's or the file's name as folder_id.
FOLDER_ID = (
    "A folder's id, as find_folders returns it: never the folder's name or a "
    "file's name."
)
# What a refused call whose folder_id doesn't fit adds to its error.
FOLDER_ID_HINT = "folder_id takes a folder's id from find_folders, not a name"


@dataclass(frozen=True)
class ErrorAnswer:
    kind: str  # malformed_arguments, not_found, not_allowed, unavailable, unknown_tool
    message: str

    def as_dict(self) -> dict:
        return {"error": self.kind, "message": self.message}


@dataclass(frozen=True)
class Answer:
    """One call's outcome: `structured` (citations and result) or `error`."""

    tool: str
    structured: dict | None = None
    error: ErrorAnswer | None = None
    api_status: int | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class ServerTool:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    run: Callable[[ApiClient, Any], Awaitable[dict | ErrorAnswer]]

    def input_schema(self) -> dict:
        return _schema(self.input_model)

    def output_schema(self) -> dict:
        return _schema(self.output_model)


def _schema(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()
    schema.pop("title", None)
    for prop in schema.get("properties", {}).values():
        prop.pop("title", None)
    return schema


def answer_model(name: str, result: type[BaseModel]) -> type[BaseModel]:
    return create_model(
        name,
        citations=(
            list[str],
            Field(description="Where every value of the result comes from."),
        ),
        result=(result, ...),
    )


def cited(result: dict, citations: list[str]) -> dict:
    return {"citations": citations, "result": result}


def api_error(e: ApiError) -> ErrorAnswer:
    """
    The API's refusal as the client reads it. A 400 is the call's fault
    (an argument the schema allows but the API doesn't know), so it is
    malformed_arguments, which the client can correct; only what is left
    (a 5xx, a failed login) is "unavailable", which an eval stops on as on
    an outage.
    """
    if e.status == 400:
        return ErrorAnswer("malformed_arguments", str(e))
    if e.status == 404:
        return ErrorAnswer("not_found", str(e))
    if e.status == 403:
        return ErrorAnswer("not_allowed", str(e))
    return ErrorAnswer("unavailable", str(e))


@dataclass(frozen=True)
class McpTools:
    """
    What a pack offers the server: `tools`, its tools over a folder, listed
    after the core's finders and document tools; and its part of the
    server's instructions, after the core's, in the registry's order.
    """

    tools: tuple[ServerTool, ...]
    instructions: str
