"""
The finance pack's MCP server tools: find_folders, and the finance chat's
folder tools (list_invoices, find_invoice_values, spend_over_time, from
domains/finance/chat.py), each with a `folder_id` added to its input.
Their sums are worked out by code, as in the app's chat, and cited to
every line they add.

    folder:<id>                        the folder's name, as created

See docs/adr/0012-shared-tool-layer.md.
"""

import json

from pydantic import BaseModel, ConfigDict, Field, create_model

from domains.finance import chat as invoice_chat
from intellidocs_mcp.api import ApiClient
from intellidocs_mcp.shell import (
    UUID_PATTERN,
    ErrorAnswer,
    McpTools,
    ServerTool,
    answer_model,
    cited,
)
from tools.base import ToolInput, ToolOutput

# The pack's part of the server's instructions (text a client model reads).
INSTRUCTIONS = (
    "For invoices, find the folder with find_folders, then list_invoices, "
    "find_invoice_values or spend_over_time; sums are worked out for you. "
)

FOLDER_DOMAIN = "finance"


class FindFoldersInput(ToolInput):
    pass


class FolderEntry(ToolOutput):
    folder_id: str
    name: str
    created_at: str
    documents: int | None
    cite: str


class FindFoldersOutput(ToolOutput):
    folders: list[FolderEntry]


async def _find_folders(api: ApiClient, args: FindFoldersInput) -> dict:
    rows = await api.get(
        "/cases", tool="find_folders", params={"domain": FOLDER_DOMAIN}
    )
    folders = [
        FolderEntry(
            folder_id=f["id"],
            name=f["name"],
            created_at=f["created_at"],
            documents=f.get("documents"),
            cite=f"folder:{f['id']}",
        )
        for f in rows
    ]
    out = FindFoldersOutput(folders=folders)
    return cited(out.model_dump(mode="json"), [f.cite for f in folders])


FIND_FOLDERS = ServerTool(
    name="find_folders",
    description=(
        "List your organisation's folders of invoices: each one's id, name, "
        "creation time and number of documents."
    ),
    input_model=FindFoldersInput,
    output_model=answer_model("FindFoldersAnswer", FindFoldersOutput),
    run=_find_folders,
)


class FolderResult(BaseModel):
    """A folder tool's result, as the invoice chat gives it, with its folder."""

    model_config = ConfigDict(extra="allow")
    folder_id: str


async def _folder_scope(api: ApiClient, folder_id: str, tool: str):
    """The folder's finished invoices, each read once: an exact copy of an
    earlier upload is left out, as the app's chat leaves it out."""
    listed = await api.get(f"/cases/{folder_id}/documents", tool=tool)
    rows = []
    # Oldest first, as the app's chat reads them.
    for d in sorted(listed, key=lambda d: (d["uploaded_at"], d["id"])):
        if d.get("duplicate_of"):
            continue
        status = d.get("insight_status") or "not_started"
        record = None
        if status in invoice_chat.FINISHED:
            data = await api.get(f"/documents/{d['id']}/record", tool=tool)
            record = data["record"]
        rows.append((d["id"], d["original_name"], status, record, None))
    return invoice_chat.scope_of(rows, folder_id, None)


def _folder_tool(name: str, description: str) -> ServerTool:
    input_model = create_model(
        "".join(p.title() for p in name.split("_")) + "McpInput",
        __base__=invoice_chat.INPUTS[name],
        folder_id=(
            str,
            Field(
                pattern=UUID_PATTERN, description="A folder's id, from find_folders."
            ),
        ),
    )

    async def run(api: ApiClient, args) -> dict | ErrorAnswer:
        scope = await _folder_scope(api, args.folder_id, name)
        rest = args.model_dump(mode="json", exclude={"folder_id"}, exclude_unset=True)
        called = invoice_chat.call(scope, name, rest)
        if not called.ok:
            error = json.loads(called.for_model)
            return ErrorAnswer(error["error"], error["message"])
        structured = called.structured
        return cited(
            {**structured["result"], "folder_id": args.folder_id},
            structured["citations"],
        )

    return ServerTool(
        name=name,
        description=description + " Give the folder's id as folder_id.",
        input_model=input_model,
        output_model=answer_model(
            input_model.__name__.replace("Input", "Answer"), FolderResult
        ),
        run=run,
    )


FOLDER_TOOLS = (
    _folder_tool(
        invoice_chat.LIST_INVOICES,
        "List a folder's invoices and receipts that can be read: each one's id, "
        "type, date, vendor, invoice number, total, file name and review status.",
    ),
    _folder_tool(
        invoice_chat.FIND_INVOICE_VALUES,
        invoice_chat.DESCRIPTIONS[invoice_chat.FIND_INVOICE_VALUES],
    ),
    _folder_tool(
        invoice_chat.SPEND_OVER_TIME,
        invoice_chat.DESCRIPTIONS[invoice_chat.SPEND_OVER_TIME],
    ),
)


MCP = McpTools(
    finders=(), tools=(FIND_FOLDERS, *FOLDER_TOOLS), instructions=INSTRUCTIONS
)
