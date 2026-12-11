"""
The medical pack's MCP server tool: find_values
(domains/medical/chat/values.py, which the in-app chat offers too), with a
`folder_id` added to its input: one test's values across the medical
documents of a folder (a patient's, or a custom folder's). It makes one
request for the folder's documents and one per finished medical document
it reads, each labelled with the tool, so each is one audit row naming it.
The core's find_folders and list_documents find the folder.

See docs/adr/0012-shared-tool-layer.md.
"""

from pydantic import Field

import domains
import tools as shared
from domains.medical.chat import values
from intellidocs_mcp.api import ApiClient
from intellidocs_mcp.folders import folder_documents, folder_listing
from intellidocs_mcp.shell import (
    UUID_PATTERN,
    ErrorAnswer,
    McpTools,
    ServerTool,
    answer_model,
    cited,
)
from tools.base import ToolSource

DOMAIN = "medical"

# The pack's part of the server's instructions (text a client model reads).
INSTRUCTIONS = (
    "For medical records, find_values gives one test's values across all of a "
    "folder's medical documents. "
)


# -------------------------------------------------------------------
# find_values, over the folder's finished medical documents
# -------------------------------------------------------------------
# The document states find_values reads, as the chat does: documents still
# processing, failed or never started have no finished record.
# See docs/adr/0017-questions-on-a-patients-records.md.
FINISHED = ("checks_passed", "needs_review", "verified")


class FindValuesMcpInput(values.FIND_VALUES.input_model):
    folder_id: str = Field(
        pattern=UUID_PATTERN, description="A folder's id, from find_folders."
    )


class FindValuesMcpResult(values.FIND_VALUES.output_model):
    folder_id: str


async def _find_values(api: ApiClient, args: FindValuesMcpInput) -> dict:
    listed = await folder_documents(api, args.folder_id, "find_values")
    documents = []
    for doc_id, name, _at, status, _copy in folder_listing(listed, DOMAIN):
        if status not in FINISHED:
            continue
        data = await api.get(f"/documents/{doc_id}/record", tool="find_values")
        record = domains.load_record(data["record"])
        source = ToolSource(pages=tuple(record.pages), record=record)
        documents.append(values.PatientDocument(doc_id, source, name))
    rest = args.model_dump(exclude={"folder_id"})
    outcome = shared.invoke(values.PATIENT_TOOLS, "find_values", rest, documents)
    if not outcome.ok:
        return ErrorAnswer(outcome.error.kind, outcome.error.message)
    result = outcome.output.model_dump(mode="json")
    result["folder_id"] = args.folder_id
    return cited(result, [v["cite"] for v in result["values"]])


FIND_VALUES = ServerTool(
    name="find_values",
    # Its own text, not the chat tool's: a folder can hold several patients'.
    description=(
        "Find one test's (or vital's) values across all of a folder's medical "
        "documents, oldest first: each value as printed, its unit, ranges and "
        "flag, the document's id, file name, type and date, the review status, "
        "the cited lines and its citation. Use it for questions about a trend or earlier "
        "values. A custom folder can hold several patients' documents: "
        "list_documents gives the folder each one is filed in. Give the "
        "folder's id as folder_id."
    ),
    input_model=FindValuesMcpInput,
    output_model=answer_model("FindValuesAnswer", FindValuesMcpResult),
    run=_find_values,
)


MCP = McpTools(tools=(FIND_VALUES,), instructions=INSTRUCTIONS)
