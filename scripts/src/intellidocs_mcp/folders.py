"""
The MCP server's two finders, the core's: find_folders (the organisation's
folders: one per case its documents were filed under, custom folders a
person made, and the folders of documents no pack files) and
list_documents (a folder's documents, or the organisation's), which lead
to a document's id for the document tools and a folder's id for each
pack's tools. Each call is one GET to the Go API, labelled with the tool.

    folder:<id>                        the folder's name, as created

See docs/adr/0019-intellidocs-routing-filing-and-folders.md and
docs/adr/0012-shared-tool-layer.md.
"""

from typing import Literal

from pydantic import Field

import domains
from intellidocs_mcp.api import ApiClient
from intellidocs_mcp.shell import (
    FOLDER_ID,
    UUID_PATTERN,
    ErrorAnswer,
    ServerTool,
    answer_model,
    cited,
)
from tools.base import ToolInput, ToolOutput

# The core's part of the server's instructions (text a client model reads).
INSTRUCTIONS = (
    "IntelliDocs holds an organisation's documents, transcribed and parsed, "
    "and files each in a folder for the case it belongs to; people also make "
    "custom folders that gather documents of any kind. These tools read them; "
    "they never infer or advise. Find a folder with find_folders, its "
    "documents with list_documents, then read a document with list_items, "
    "get_item, search_transcription or get_lines. "
)


def folder_listing(rows: list[dict], domain: str | None = None):
    """
    The live documents of a folder's listing (GET /folders/{id}/documents)
    a pack's tool reads: its own domain's when `domain` is given, as
    (id, file name, upload time, status, duplicate_of), newest first as
    listed.
    """
    return [
        (
            d["document_id"],
            d["original_name"],
            d["uploaded_at"],
            d.get("status") or "not_started",
            d.get("duplicate_of"),
        )
        for d in rows
        if domain is None or d.get("domain") == domain
    ]


async def folder_documents(api: ApiClient, folder_id: str, tool: str) -> list[dict]:
    """A folder's documents as the API lists them (one request, one audit row)."""
    body = await api.get(f"/folders/{folder_id}/documents", tool=tool)
    return body["documents"]


# -------------------------------------------------------------------
# find_folders
# -------------------------------------------------------------------
class FindFoldersInput(ToolInput):
    kind: Literal["entity", "custom", "system"] | None = Field(
        default=None,
        description="entity (one case's folder, filed by its name), custom (a "
        "folder a person made) or system (documents not yet filed, or of no "
        "kind these tools read); leave out for every kind.",
    )
    domain: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        pattern=r"^[a-z_]+$",
        description="Only the case folders of this kind of document; leave out "
        "for all.",
    )


class FolderEntry(ToolOutput):
    folder_id: str
    name: str
    kind: str
    domain: str | None
    documents: int | None
    attention: int | None = Field(
        description="How many of its documents await a person's review or failed."
    )
    cite: str


class FindFoldersOutput(ToolOutput):
    folders: list[FolderEntry]


async def _find_folders(api: ApiClient, args: FindFoldersInput) -> dict | ErrorAnswer:
    # A domain no pack has is refused before any request, with the ones
    # there are, so the client can correct it: in an MCP client eval a first
    # call asked for a kind of document by its own word, not a pack's name.
    known = domains.names()
    if args.domain is not None and args.domain not in known:
        return ErrorAnswer(
            "malformed_arguments",
            f"domain is one of: {', '.join(known)}; leave it out for every folder",
        )
    params = {k: v for k, v in (("kind", args.kind), ("domain", args.domain)) if v}
    rows = await api.get("/folders", tool="find_folders", params=params or None)
    folders = [
        FolderEntry(
            folder_id=f["id"],
            name=f["name"],
            kind=f["kind"],
            domain=f.get("domain"),
            documents=f.get("documents"),
            attention=f.get("attention"),
            cite=f"folder:{f['id']}",
        )
        for f in rows
    ]
    out = FindFoldersOutput(folders=folders)
    return cited(out.model_dump(mode="json"), [f.cite for f in folders])


FIND_FOLDERS = ServerTool(
    name="find_folders",
    description=(
        "List your organisation's folders, by kind and name: each one's id, "
        "name, kind, the kind of document it holds, and how many documents it "
        "holds and need attention."
    ),
    input_model=FindFoldersInput,
    output_model=answer_model("FindFoldersAnswer", FindFoldersOutput),
    run=_find_folders,
)


# -------------------------------------------------------------------
# list_documents
# -------------------------------------------------------------------
class ListDocumentsInput(ToolInput):
    folder_id: str | None = Field(
        default=None,
        pattern=UUID_PATTERN,
        description=FOLDER_ID + " Leave out to list the organisation's documents.",
    )


class DocumentEntry(ToolOutput):
    document_id: str
    original_name: str
    uploaded_at: str
    domain: str | None = Field(
        description="The kind of document, which decides the tools that read "
        "it; other (read only by the document tools), or null while undecided."
    )
    document_type: str | None = Field(description="Its type as read, if any.")
    status: str = Field(
        description="checks_passed (every value passed its checks; awaiting a "
        "person's sign-off), verified (a person signed it off), needs_review "
        "(some values await a person, or all were reviewed and it awaits the "
        "sign-off), processing, failed or not_started."
    )
    folder_id: str | None = Field(description="The folder it is filed in, if any.")
    duplicate_of: str | None = Field(
        description="The earlier upload this one is an exact copy of, if any."
    )
    cite: str


class ListDocumentsOutput(ToolOutput):
    folder_id: str | None
    documents: list[DocumentEntry]
    more: bool = Field(
        description="True when the list holds more documents than one answer "
        "gives: ask about a folder instead."
    )


async def _list_documents(api: ApiClient, args: ListDocumentsInput) -> dict:
    path = f"/folders/{args.folder_id}/documents" if args.folder_id else "/documents"
    body = await api.get(path, tool="list_documents")
    docs = [
        DocumentEntry(
            document_id=d["document_id"],
            original_name=d["original_name"],
            uploaded_at=d["uploaded_at"],
            domain=d.get("domain") or None,
            document_type=d.get("document_type"),
            status=d.get("status") or "not_started",
            folder_id=d.get("folder_id"),
            duplicate_of=d.get("duplicate_of"),
            cite=f"document:{d['document_id']}",
        )
        for d in body["documents"]
    ]
    out = ListDocumentsOutput(
        folder_id=args.folder_id,
        documents=docs,
        more=body.get("next_before") is not None,
    )
    return cited(out.model_dump(mode="json"), [d.cite for d in docs])


LIST_DOCUMENTS = ServerTool(
    name="list_documents",
    description=(
        "List a folder's documents (filed in it, or put in a custom folder), or "
        "the organisation's, newest first: each one's id, file name, upload "
        "time, kind, type and processing status. Values in a needs_review "
        "document may still be wrong."
    ),
    input_model=ListDocumentsInput,
    output_model=answer_model("ListDocumentsAnswer", ListDocumentsOutput),
    run=_list_documents,
)

FINDERS = (FIND_FOLDERS, LIST_DOCUMENTS)
