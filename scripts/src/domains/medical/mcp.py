"""
The medical pack's MCP server tools: find_patients and list_documents,
which find a patient's documents, and find_values
(domains/medical/chat/values.py, which the in-app chat offers too), with a
`patient_id` added to its input. find_values makes one request for the
patient's documents and one per finished document it reads, each labelled
with the tool, so each is one audit row naming it.

    patient:<id>                       the patient's registration

See docs/adr/0012-shared-tool-layer.md.
"""

from pydantic import Field

import domains
import tools as shared
from domains.medical.chat import values
from intellidocs_mcp.api import ApiClient
from intellidocs_mcp.shell import (
    UUID_PATTERN,
    ErrorAnswer,
    McpTools,
    ServerTool,
    answer_model,
    cited,
)
from tools.base import ToolInput, ToolOutput, ToolSource

# Most patients find_patients returns; a broader search should be narrowed.
MAX_PATIENTS = 25

# The pack's part of the server's instructions (text a client model reads).
INSTRUCTIONS = (
    "Med-Sum holds hospital staff's medical documents, transcribed and parsed. "
    "These tools read them; they never infer or advise. Find the patient with "
    "find_patients, their documents with list_documents, then read a "
    "document with list_items, get_item, search_transcription or get_lines; "
    "find_values gives one test's values across all of a patient's documents. "
)


class FindPatientsInput(ToolInput):
    query: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Part of the patient's name, or the start of the MRN; "
        "leave out to list the organisation's patients.",
    )


class PatientEntry(ToolOutput):
    patient_id: str
    full_name: str
    mrn: str | None  # optional (docs/adr/0015-patient-records-on-the-desktop.md)
    date_of_birth: str | None
    age_years: int | None
    sex: str | None
    cite: str


class FindPatientsOutput(ToolOutput):
    patients: list[PatientEntry]
    more: bool = Field(description=f"True when more than {MAX_PATIENTS} matched.")


async def _find_patients(api: ApiClient, args: FindPatientsInput) -> dict:
    params = {"q": args.query} if args.query else None
    rows = await api.get("/patients", tool="find_patients", params=params)
    patients = [
        PatientEntry(
            patient_id=p["id"],
            full_name=p["full_name"],
            mrn=p.get("mrn"),
            date_of_birth=p.get("date_of_birth"),
            age_years=p.get("age_years"),
            sex=p.get("sex"),
            cite=f"patient:{p['id']}",
        )
        for p in rows[:MAX_PATIENTS]
    ]
    out = FindPatientsOutput(patients=patients, more=len(rows) > MAX_PATIENTS)
    return cited(out.model_dump(mode="json"), [p.cite for p in patients])


FIND_PATIENTS = ServerTool(
    name="find_patients",
    description=(
        "Find patients of your organisation by part of the name or the start "
        f"of the MRN (at most {MAX_PATIENTS}). Returns each patient's id, name, "
        "MRN, date of birth (or age) and sex, as registered."
    ),
    input_model=FindPatientsInput,
    output_model=answer_model("FindPatientsAnswer", FindPatientsOutput),
    run=_find_patients,
)


class ListDocumentsInput(ToolInput):
    patient_id: str = Field(
        pattern=UUID_PATTERN, description="A patient's id, from find_patients."
    )


class DocumentEntry(ToolOutput):
    document_id: str
    original_name: str
    uploaded_at: str
    insight_status: str | None = Field(
        description="checks_passed (every value passed its checks; awaiting a "
        "clinician's sign-off), verified (a clinician signed it off), "
        "needs_review (some values await a clinician, or all were reviewed and "
        "it awaits the sign-off), processing, failed or not_started."
    )
    duplicate_of: str | None = Field(
        description="The earlier upload this one is an exact copy of, if any."
    )
    cite: str


class ListDocumentsOutput(ToolOutput):
    patient_id: str
    documents: list[DocumentEntry]


async def _list_documents(api: ApiClient, args: ListDocumentsInput) -> dict:
    rows = await api.get(
        f"/patients/{args.patient_id}/documents", tool="list_documents"
    )
    docs = [
        DocumentEntry(
            document_id=d["id"],
            original_name=d["original_name"],
            uploaded_at=d["uploaded_at"],
            insight_status=d.get("insight_status") or None,
            duplicate_of=d.get("duplicate_of"),
            cite=f"document:{d['id']}",
        )
        for d in rows
    ]
    out = ListDocumentsOutput(patient_id=args.patient_id, documents=docs)
    return cited(out.model_dump(mode="json"), [d.cite for d in docs])


LIST_DOCUMENTS = ServerTool(
    name="list_documents",
    description=(
        "List a patient's documents, newest first: each one's id, file name, "
        "upload time and processing status. Values in a needs_review document "
        "may still be wrong."
    ),
    input_model=ListDocumentsInput,
    output_model=answer_model("ListDocumentsAnswer", ListDocumentsOutput),
    run=_list_documents,
)


# -------------------------------------------------------------------
# find_values, over the patient's finished documents
# -------------------------------------------------------------------
# The document states find_values reads, as the chat does: documents still
# processing, failed or never started have no finished record.
# See docs/adr/0017-questions-on-a-patients-records.md.
FINISHED = ("checks_passed", "needs_review", "verified")


class FindValuesMcpInput(values.FIND_VALUES.input_model):
    patient_id: str = Field(
        pattern=UUID_PATTERN, description="A patient's id, from find_patients."
    )


class FindValuesMcpResult(values.FIND_VALUES.output_model):
    patient_id: str


async def _find_values(api: ApiClient, args: FindValuesMcpInput) -> dict:
    rows = await api.get(f"/patients/{args.patient_id}/documents", tool="find_values")
    documents = []
    for d in rows:
        if d.get("insight_status") not in FINISHED:
            continue
        data = await api.get(f"/documents/{d['id']}/record", tool="find_values")
        record = domains.load_record(data["record"])
        source = ToolSource(pages=tuple(record.pages), record=record)
        documents.append(values.PatientDocument(d["id"], source))
    rest = args.model_dump(exclude={"patient_id"})
    outcome = shared.invoke(values.PATIENT_TOOLS, "find_values", rest, documents)
    if not outcome.ok:
        return ErrorAnswer(outcome.error.kind, outcome.error.message)
    result = outcome.output.model_dump(mode="json")
    result["patient_id"] = args.patient_id
    return cited(result, [v["cite"] for v in result["values"]])


FIND_VALUES = ServerTool(
    name="find_values",
    description=values.FIND_VALUES.description
    + " Give the patient's id as patient_id.",
    input_model=FindValuesMcpInput,
    output_model=answer_model("FindValuesAnswer", FindValuesMcpResult),
    run=_find_values,
)


MCP = McpTools(
    finders=(FIND_PATIENTS, LIST_DOCUMENTS),
    tools=(FIND_VALUES,),
    instructions=INSTRUCTIONS,
)
