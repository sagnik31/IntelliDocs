"""
The pipeline graph's state: what the nodes read and write as a document
goes through its nodes (pipeline/nodes.py).

The state is checkpointed after every node, so it holds document content
(transcriptions, the parse, the record) but never page images: a page is
kept as its number, hash, size and dimensions, and the transcribe node
renders it again from the stored file when it needs the pixels.

Nodes return only the keys they change. Every key overwrites, except
`transcriptions`, which merges by page number so that one page can be
transcribed (or re-transcribed by a repair) on its own.

Values are the record's Pydantic models. The checkpointer only restores
the types listed by checkpoint_types(), which are found by walking these
annotations, so a type added here is allowed without a second list to
keep in step.
"""

import dataclasses
import enum
import typing
from typing import Annotated, Literal

from pydantic import BaseModel, Field

# From typing_extensions for Python 3.10, which the desktop build runs:
# typing.NotRequired is 3.11+, and the TypedDict that honours it must come
# from the same module.
from typing_extensions import NotRequired, TypedDict

from pipeline.parts import PartResult
from pipeline.route import Routed
from pipeline.signals import SignalHit
from pipeline.tool_repair import RepairRecord
from record.common import Provenance, Strict
from record.pages import PageTranscription

# What each pack's run holds, every pack's as one type (domains/state_types.py).
from domains.state_types import (
    AnyDocType,
    AnyFinding,
    AnyParse,
    AnyRecord,
    Expected,
    Peer,
)

ModelRole = Literal["primary", "fallback"]
# No run ends verified: see finish() in pipeline/nodes.py.
EndState = Literal["checks_passed", "needs_review", "failed"]


class PageImage(Strict):
    """A rendered page as the state keeps it: never the image itself."""

    page: int = Field(ge=1)
    sha256: str
    size_bytes: int = Field(ge=0)
    width: int = Field(ge=1)
    height: int = Field(ge=1)


def merge_pages(
    current: list[PageTranscription] | None, update: list[PageTranscription] | None
) -> list[PageTranscription]:
    """
    Reducer for `transcriptions`: pages from the update replace the pages
    with the same number, the others stay, and the result is in page order.
    """
    by_page = {p.page: p for p in current or []}
    by_page.update({p.page: p for p in update or []})
    return [by_page[n] for n in sorted(by_page)]


class KeptParse(Strict):
    """
    The validated parse with the fewest error findings so far, with what
    validate built from it and what produced it. The run ends with it
    when a later parse has more errors (best_parse in pipeline/nodes.py).
    """

    errors: int = Field(ge=0)
    record: AnyRecord
    findings: list[AnyFinding]
    parse: AnyParse
    part_results: list[PartResult]
    parse_provenance: Provenance | None = None
    part_provenance: list[Provenance | None] = []
    parse_model_role: ModelRole | None = None
    parse_truncated: bool = False
    parse_conflicts: list[dict] = []


class GraphState(TypedDict):
    # Given when the run starts -------------------------------------------
    document_id: str
    # The domain pack that reads the document (docs/adr/0018-domain-packs.md):
    # its case's, or `undecided` until the route step decides it, which then
    # names a pack or a stand-in for documents no pack reads (`other`,
    # `undecided`). Every state names it.
    domain: NotRequired[str]
    # The stored upload (absolute path). A path, never file content; it is
    # stored in the checkpoint and never logged.
    file_path: NotRequired[str]
    # The uploader's name, kept on the record (SourceDocument.uploaded_by).
    uploaded_by: NotRequired[str | None]
    # Who the document was uploaded for, for validator 9 (patient match).
    # Until patients are records of their own, only the uploader's name.
    expected_patient: NotRequired[Expected | None]
    # Where a person placed the document, so it isn't filed by its printed
    # name (pipeline/filing.py): "owner" (uploaded into its case), "hint"
    # ("for <entity> X" at upload) or "moved"; None to file it by its name.
    # Absent means "owner": every document is uploaded into its case until
    # folders exist.
    placed: NotRequired[str | None]
    # How a person named the domain of a document uploaded to no case
    # ("chosen" or "confirmed"), for the route step's decision; absent for
    # a case's document, whose domain is its case's ("owner").
    domain_source: NotRequired[str]
    # What the pack's checks need of the case's other documents (a
    # duplicate check's, say); read when the run starts (document_jobs.py).
    case_peers: NotRequired[list[Peer]]
    # For a document uploaded to no case and not yet routed: each pack's
    # case_peers from the organisation's documents of its domain; the route
    # step keeps the one its domain needs as case_peers.
    peers_by_domain: NotRequired[dict[str, list[Peer]]]

    # route ---------------------------------------------------------------
    # How the domain was decided, as the decision trail has it.
    route: NotRequired[Routed | None]

    # classify ------------------------------------------------------------
    doc_type: NotRequired[AnyDocType | None]
    # The model's label and the keyword check named different types (LC-15).
    classify_disagree: NotRequired[bool]

    # transcribe ----------------------------------------------------------
    # Pages in the file, which can be more than are transcribed (page cap).
    pages_in_file: NotRequired[int]
    pages: NotRequired[list[PageImage]]
    # Numbered lines per page; each carries the PDF's own text for that
    # page (text_layer) when the file has one.
    transcriptions: NotRequired[Annotated[list[PageTranscription], merge_pages]]
    # Pages whose transcription hit the token cap on every model; each is
    # in `transcriptions` with no lines (signal LC-02).
    capped_pages: NotRequired[list[int]]
    # Pages whose transcription prompt may have been cut to fit the
    # model's context window (signal LC-18).
    truncated_pages: NotRequired[list[int]]
    # Pages whose reading may have stopped at a printed end marker: the page
    # text holds it, or the reply went on after it (signal LC-21).
    marker_pages: NotRequired[list[int]]

    # parse and repair ----------------------------------------------------
    # The document is parsed in parts (pipeline/parts.py, planned by the
    # case's pack from the transcriptions): each part's latest reply, in
    # part order. Empty when a round of parsing starts (the first parse,
    # and the fallback's).
    part_results: NotRequired[list[PartResult]]
    # The parts' parses merged, once every part has one that fit; None
    # while parts are pending or when one was refused.
    parse: NotRequired[AnyParse | None]
    # Why parts' replies were refused (not JSON, not the schema, cut off),
    # one line each; None after a merged parse.
    parse_error: NotRequired[str | None]
    # Parse attempts so far with the model in use (1 = the first round of
    # parts, then one per repair).
    parse_attempts: NotRequired[int]
    model_role: NotRequired[ModelRole]
    # Of the primary's attempts, those the fallback model answered alone (it
    # stands in inside a call): they count toward its own budget.
    fallback_attempts: NotRequired[int]
    # What produced the last merged parse: the first part's step (for the
    # document's and patient's details), each part's own (for its items),
    # and the role of the model, fallback if any part's was.
    parse_provenance: NotRequired[Provenance | None]
    part_provenance: NotRequired[list[Provenance | None]]
    parse_model_role: NotRequired[ModelRole | None]
    # A part of the last merged parse had its prompt cut (signal LC-18).
    parse_truncated: NotRequired[bool]
    # Patient details or dates the parts print differently, which the merge
    # resolved by keeping the first part's: {"field", "parts"} each (LC-20).
    parse_conflicts: NotRequired[list[dict]]
    # Repairs so far, over both models (signal OP-2).
    repairs: NotRequired[int]
    # What each part's repair took (variant, turns, tool calls, tokens,
    # seconds): counts only, for the eval's repair rows.
    repair_log: NotRequired[list[RepairRecord]]

    # validate ------------------------------------------------------------
    # The last record validated. A later parse that fails leaves it.
    record: NotRequired[AnyRecord | None]
    findings: NotRequired[list[AnyFinding]]
    # Whether `record` was built from a parse (False: its pages alone).
    record_parsed: NotRequired[bool]
    # The validated parse with the fewest error findings, the later one on
    # a tie: render puts it back when the last one has more errors, so a
    # run that gives up keeps the best record it had.
    kept: NotRequired[KeptParse | None]

    # finish --------------------------------------------------------------
    signals: NotRequired[list[SignalHit]]

    # render --------------------------------------------------------------
    # The document page, built by code from the record.
    insight_html: NotRequired[str | None]
    # The run ends with an earlier parse's record than the last validated.
    kept_earlier: NotRequired[bool]

    # end -----------------------------------------------------------------
    end_state: NotRequired[EndState | None]
    # Why the run failed, for the database; never logged.
    error: NotRequired[str | None]


def initial_state(
    document_id: str,
    *,
    file_path: str | None = None,
    uploaded_by: str | None = None,
    expected_patient: Expected | None = None,
    domain: str,
    case_peers: list[Peer] | None = None,
) -> GraphState:
    """
    The state a run starts from. `domain` is the case's pack, or
    `undecided` for a document the route step is to route. `case_peers` are what the pack's checks need of the case's
    other documents (domains.DomainPack.case_peers).
    """
    state = GraphState(
        document_id=str(document_id),
        domain=domain,
        uploaded_by=uploaded_by,
        expected_patient=expected_patient,
        transcriptions=[],
        findings=[],
        part_results=[],
        parse_attempts=0,
        model_role="primary",
    )
    if file_path is not None:
        state["file_path"] = str(file_path)
    if case_peers is not None:
        state["case_peers"] = list(case_peers)
    return state


# -------------------------------------------------------------------
# Types the checkpointer may restore
# -------------------------------------------------------------------
def _classes_in(annotation, found: dict[str, type]) -> None:
    """Every model, enum and dataclass an annotation can hold, recursively."""
    for arg in typing.get_args(annotation):
        _classes_in(arg, found)
    origin = typing.get_origin(annotation)
    if origin is not None or not isinstance(annotation, type):
        return
    key = f"{annotation.__module__}.{annotation.__qualname__}"
    if key in found:
        return
    if issubclass(annotation, BaseModel):
        found[key] = annotation
        for field in annotation.model_fields.values():
            _classes_in(field.annotation, found)
    elif issubclass(annotation, enum.Enum):
        found[key] = annotation
    elif dataclasses.is_dataclass(annotation):
        found[key] = annotation
        for hint in typing.get_type_hints(annotation).values():
            _classes_in(hint, found)


def checkpoint_types() -> list[tuple[str, str]]:
    """
    (module, class name) of every model, enum and dataclass the state can
    hold, nested ones included: the checkpointer's msgpack allowlist.
    """
    found: dict[str, type] = {}
    for hint in typing.get_type_hints(GraphState, include_extras=True).values():
        _classes_in(hint, found)
    return sorted((cls.__module__, cls.__qualname__) for cls in found.values())
