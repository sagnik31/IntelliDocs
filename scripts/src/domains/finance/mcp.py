"""
The finance pack's MCP server tools: the finance chat's folder tools
(list_invoices, find_invoice_values, spend_over_time, from
domains/finance/chat.py), each with a `folder_id` added to its input: they
read the finance documents of a folder (a vendor's, or a custom folder's).
Their sums are worked out by code, as in the app's chat, and cited to
every line they add. The core's find_folders and list_documents find the
folder.

See docs/adr/0012-shared-tool-layer.md.
"""

import json

from pydantic import BaseModel, ConfigDict, Field, create_model

from domains.finance import chat as invoice_chat
from intellidocs_mcp.api import ApiClient
from intellidocs_mcp.folders import folder_documents, folder_listing
from intellidocs_mcp.shell import (
    FOLDER_ID,
    UUID_PATTERN,
    ErrorAnswer,
    McpTools,
    ServerTool,
    answer_model,
    cited,
)

# The pack's part of the server's instructions (text a client model reads).
INSTRUCTIONS = (
    "For invoices, list_invoices, find_invoice_values or spend_over_time read "
    "a folder's invoices; sums and counts are worked out for you. Never add up "
    "or count amounts yourself: a folder's or a vendor's total is "
    "find_invoice_values' sum or spend_over_time's total. Quote a sum or a "
    "count with every citation the tool gave for it, exactly as given. "
)

FOLDER_DOMAIN = "finance"


class FolderResult(BaseModel):
    """A folder tool's result, as the invoice chat gives it, with its folder."""

    model_config = ConfigDict(extra="allow")
    folder_id: str


async def _folder_scope(api: ApiClient, folder_id: str, tool: str):
    """The folder's finished invoices, each read once: an exact copy of an
    earlier upload is left out, as the app's chat leaves it out."""
    listed = folder_listing(await folder_documents(api, folder_id, tool), FOLDER_DOMAIN)
    rows = []
    # Oldest first, as the app's chat reads them.
    for doc_id, name, _at, status, copy_of in sorted(
        listed, key=lambda d: (d[2], d[0])
    ):
        if copy_of:
            continue
        record = None
        if status in invoice_chat.FINISHED:
            data = await api.get(f"/documents/{doc_id}/record", tool=tool)
            record = data["record"]
        rows.append((doc_id, name, status, record, None))
    return invoice_chat.scope_of(rows, folder_id, None)


def _folder_tool(name: str, description: str) -> ServerTool:
    input_model = create_model(
        "".join(p.title() for p in name.split("_")) + "McpInput",
        __base__=invoice_chat.INPUTS[name],
        folder_id=(
            str,
            Field(pattern=UUID_PATTERN, description=FOLDER_ID),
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
        "type, date, vendor, invoice number, total, file name and review status. "
        + invoice_chat.COUNT_BY_CODE,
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


MCP = McpTools(tools=FOLDER_TOOLS, instructions=INSTRUCTIONS)
