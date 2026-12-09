"""
What a domain pack provides to the core. See docs/adr/0018-domain-packs.md.

The core (the graph and its nodes, model calls, jobs, runs, tools, the
chat's loop and answer check, the eval harness) knows nothing about any
domain's documents. Everything domain-specific it asks the case's pack
for, through this protocol: the document types and the classify rule
among them, the prompts, the parse schemas and the record they build, the
validators and the signals that are domain rules, and the pages.

A pack is a Python package listed in the static registry
(domains/__init__.py); a case's pack is chosen when the case is created,
never by a model.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel


@dataclass(frozen=True)
class Case:
    """A case as the core sees it: a pack's name and the case's id there."""

    domain: str
    id: str


@runtime_checkable
class KeywordCheck(Protocol):
    """The keyword rule's opinion of a document's type, and what it saw."""

    @property
    def type(self) -> Enum | None: ...

    def step_output(self) -> dict:
        """What the classify step stores of the check."""


@runtime_checkable
class Decision(Protocol):
    type: Enum
    rule: str


@dataclass(frozen=True)
class BuiltSummary:
    """
    A case summary built by a pack: its page, the overview's outcome (with
    `.outcome`, `.check` and `.attempts`, logged as counts only) and the
    counts the job logs. Never a value or a name.
    """

    html: str
    overview: Any
    documents: int
    not_included: int
    awaiting: int


@runtime_checkable
class CaseSummary(Protocol):
    """
    A pack's summary of one case (a patient, a folder): facts built by code
    from the case's live records, each cited, a model-written overview its
    check decides on, and the page. The core owns the job that runs it (its
    claim, heartbeat and refresh), the store and the print endpoint. See
    docs/adr/0018-domain-packs.md.
    """

    # Where the summaries are kept: their table, its owner's id column (also
    # the documents'), the owners' table, and the label in log lines.
    table: str
    key: str
    owners: str
    label: str

    def identifiers(self, cur, owner_id: str) -> list[str]:
        """
        What a failed build's message is masked with before it is stored:
        the case's identifiers as registered and as printed in its records.
        Empty if the lookup fails. See docs/adr/0008-patient-data-protection.md.
        """

    def load_inputs(self, conn, owner_id: str) -> list:
        """The case's live documents, with their statuses and reviewed records."""

    def folder_identifiers(self, cur, folder_id: str) -> list[str]:
        """identifiers() for an entity folder: its name, details and records."""

    def load_folder_inputs(self, conn, folder_id: str) -> list:
        """load_inputs() for an entity folder: the documents filed in it."""

    def build(self, inputs: list, *, now: datetime) -> BuiltSummary:
        """The summary of those documents; raises when there is nothing to sum up."""

    def print_page(
        self,
        html: str,
        *,
        statuses: Mapping[str, str],
        version: str,
        printed_at: datetime,
    ) -> str:
        """The stored page in its print layout; ValueError if it isn't one."""


@runtime_checkable
class Filing(Protocol):
    """
    How a pack files its documents into app-made folders: the entity it
    files by, the printed name a record carries, and that name's match key.
    See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
    """

    # The entity a folder stands for ("patient", "vendor").
    entity: str
    # Whether the "for <entity> X" hint at upload places the document in
    # that folder; otherwise the document is filed by its own printed name.
    takes_hint: bool

    def printed_name(self, record: Any) -> Any:
        """The entity's printed name (a PrintedText, cited), or None."""

    def match_key(self, name: str) -> str | None:
        """The name's normalised key; None when it can't file a document."""


@runtime_checkable
class DomainPack(Protocol):
    """Everything domain-specific the core asks a pack for."""

    # The pack's registry name (stored with every run), and its version,
    # which changes when the pack's rules change.
    name: str
    version: str
    # The pack's chat: its scope, tools, prompt and refusal (chat/kit.py).
    chat: Any
    # The pack's case summary (CaseSummary).
    summary: CaseSummary
    # The signals that are the pack's own rules (pipeline.signals.Signal),
    # in the one table with the core's (pipeline.signals.SIGNALS).
    signal_rows: tuple
    # The record's item groups (fields holding a list of items), with the
    # kind each item is listed as by the read-only tools.
    item_groups: Mapping[str, str]
    # The pack's documents' types; `other_type` is kept, read and sent to
    # review, never parsed.
    document_types: type[Enum]
    other_type: Enum
    # Prompt files by the name stored on each step that sends one.
    prompt_files: Mapping[str, Path]
    # The folder of short labelled example texts the router's embedding step
    # compares a document with (scripts/routing/<domain>/*.txt); None for
    # the stand-ins, whose examples (other's) the core owns.
    routing_examples: Path | None
    # How the pack's documents are filed; None for the stand-ins, whose
    # documents are filed nowhere.
    filing: Filing | None
    # The pack's checks whose inputs are outside the document (the patient
    # it is expected to be, the pack's other documents), re-run without a
    # model when those change; None when it has none (pipeline/recheck.py).
    context_checks: Any
    # Views over the whole organisation's documents of the pack, built by
    # code with no model: name to `(conn, org_id, params) -> dict` (a
    # spend total, say). Empty when the pack has none.
    org_views: Mapping[str, Callable[..., dict]]
    classify_prompt: str
    repair_prompt: str
    # The parse prompt and parse model of each type that is parsed.
    parse_prompts: Mapping[Enum, str]
    parse_models: Mapping[Enum, type[BaseModel]]

    # --- classify ----------------------------------------------------
    def classifier_schema(self) -> dict: ...

    def classifier_label(self, reply: str) -> Enum:
        """The type a classify reply names; raises ValidationError if none."""

    def keyword_check(self, text: str) -> KeywordCheck: ...

    def decide(self, model: Enum | None, keywords: Enum | None) -> Decision: ...

    def disagree(self, model: Enum | None, keywords: Enum | None) -> bool: ...

    # --- route -------------------------------------------------------
    def routing_rules(self, text: str) -> Any:
        """
        The pack's routing rules on a document's text: the rules found and
        their score (pipeline.route.RuleEvidence). The router decides a
        domain by rule only when one pack's score clears the threshold and
        no other's comes near. See
        docs/adr/0019-intellidocs-routing-filing-and-folders.md.
        """

    # --- parse -------------------------------------------------------
    def parse_output_schema(self, doc_type: Enum) -> dict: ...

    def plan_parts(self, pages: list, doc_type: Enum) -> list:
        """The parts (pipeline.parts.ParsePart) a document is parsed in."""

    def merge_parts(self, parses: list[BaseModel]) -> BaseModel: ...

    def kept_conflicts(self, earlier: list[dict], parses: list) -> list[dict]: ...

    # --- record, checks, signals, pages ------------------------------
    def build_record(
        self,
        *,
        document_id: str,
        doc_type: Enum,
        pages: list,
        has_text_layer: bool,
        parse: BaseModel | None,
        uploaded_by: str | None = None,
    ) -> BaseModel: ...

    def validate(
        self, record: BaseModel, *, expected: Any, today: date, peers: Any = None
    ) -> list:
        """The validators' findings on a record built from a parse."""

    def collect_signals(self, **facts) -> list:
        """Every signal hit for a document at the end of its run."""

    def apply_signals(self, record: BaseModel, hits: list) -> None: ...

    def in_doubt(self, record: BaseModel) -> bool:
        """
        Whether every value of the record awaits review, whatever its own
        checks found (for instance, a document that may be someone else's).
        """

    def render(self, record: BaseModel, *, parsed: bool) -> str:
        """The document's page, built by code from its record."""

    def load_record(self, data: Mapping) -> BaseModel:
        """A stored record from its JSON, with reviewers' corrections applied."""

    def apply_review(
        self, data: Mapping, review: Any, *, today: date | None = None
    ) -> Any:
        """
        One person's review (record/review.py's ReviewRequest) applied to a
        stored record's JSON: a ReviewOutcome with the new record, the
        checks on a corrected value, the part's signal ids, the reading it
        replaced, the parts left to review, the page built again from the
        reviewed view and that view's date. Raises ReviewError for a review
        the record refuses. See docs/adr/0011-clinician-review.md.
        """

    def print_page(
        self, record: BaseModel, *, status: str, version: str, printed_at: datetime
    ) -> str:
        """The page of a loaded record in its print layout, with its header."""

    def schema_files(self) -> dict[str, dict]:
        """The pack's JSON schemas by file name, committed under scripts/schemas/."""

    def output_schemas(self) -> dict[str, dict]:
        """
        Every structured-output schema the pack's steps send the models, by
        step name; a run stores their hash (observability/versions.py).
        """

    def case_expectation(self, cur, owner_id: str) -> Any:
        """
        What the pack's checks expect of the case a document was uploaded
        to, read with `cur` when its run starts (validate's `expected`);
        None when they expect nothing of it.
        """

    def reviewed_page(self, view: BaseModel) -> str:
        """
        The document's page built again from a reviewed view (load_record),
        as a review shows it after a change to the record.
        """

    def stored_record(self, data: Mapping) -> BaseModel:
        """
        A stored record from its JSON as it is stored, without the
        corrections applied (load_record applies them): what a change to
        the stored record starts from.
        """

    def folder_expectation(self, cur, folder_id: str) -> Any:
        """
        What the pack's checks expect of a document uploaded "for" one of
        its entity folders (the hint), read with `cur` when its run starts:
        the same expectation a case of the same details gives; None when
        they expect nothing.
        """

    def case_peers(self, records: list[Mapping]) -> list | None:
        """
        What validate's `peers` needs of the case's other documents, from
        their stored records; None when the pack's checks need none.
        """

    def mcp_tools(self) -> Any:
        """
        The pack's MCP server tools (intellidocs_mcp.shell.McpTools): those
        that find its cases and documents, its tools over a case, and its
        part of the server's instructions.
        """

    # --- identifiers masked in what leaves the stores -----------------
    def expected_identifiers(self, state: Mapping) -> list: ...

    def printed_identifiers(self, holder: Any) -> list: ...

    def holder_identifiers(self, holder: Any) -> list:
        """The identifiers printed in a record or a parse of this pack."""
