"""
The stand-in the registry gives for documents no pack reads: one routed
*other* (kept, transcribed, cited, never parsed) and one whose domain
routing couldn't decide (`undecided`, which also holds a `mixed` one)
until a person chooses it. It names no pack. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

It answers the DomainPack protocol with nothing to classify, parse or
check: its record is the pages alone (record/pages_only.py), its page the
numbered transcription (views/pages.py), its signals the page hits. The
routing signals (LC-30, LC-31, LC-33) are the core's, added to every run's
hits by the graph.
"""

from datetime import date
from enum import Enum

from pipeline import signals
from pipeline.route import RuleEvidence
from record.pages_only import (
    OTHER,
    UNDECIDED,
    PagesOnlyRecord,
    PagesOnlySource,
    PagesOnlyType,
)
from views.pages import pages_html


def _reasons(record) -> list[str]:
    made_by = record.document.provenance
    return list(made_by.low_confidence_reasons) if made_by is not None else []


class NotRead(RuntimeError):
    """Asked of a document no pack reads: there is nothing to parse or review."""


class PagesOnly:
    version = "pages-only-1"
    chat = None
    summary = None
    signal_rows = ()
    item_groups: dict = {}
    document_types = PagesOnlyType
    other_type = PagesOnlyType.PAGES_ONLY
    prompt_files: dict = {}
    routing_examples = None
    filing = None
    context_checks = None
    org_views: dict = {}
    classify_prompt = ""
    repair_prompt = ""
    parse_prompts: dict = {}
    parse_models: dict = {}

    def __init__(self, name: str):
        self.name = name

    # --- classify, route, parse: nothing to do ------------------------
    def classifier_schema(self) -> dict:
        raise NotRead(f"{self.name} documents are not classified")

    def classifier_label(self, reply: str) -> Enum:
        raise NotRead(f"{self.name} documents are not classified")

    def keyword_check(self, text: str):
        raise NotRead(f"{self.name} documents are not classified")

    def decide(self, model, keywords):
        raise NotRead(f"{self.name} documents are not classified")

    def disagree(self, model, keywords) -> bool:
        return False

    def routing_rules(self, text: str) -> RuleEvidence:
        return RuleEvidence()

    def parse_output_schema(self, doc_type) -> dict:
        raise NotRead(f"{self.name} documents are not parsed")

    def plan_parts(self, pages: list, doc_type) -> list:
        return []

    def merge_parts(self, parses: list):
        raise NotRead(f"{self.name} documents are not parsed")

    def kept_conflicts(self, earlier: list[dict], parses: list) -> list[dict]:
        return []

    # --- record, checks, signals, pages ------------------------------
    def build_record(self, *, document_id, doc_type, pages, has_text_layer,
                     parse=None, uploaded_by=None) -> PagesOnlyRecord:  # fmt: skip
        return PagesOnlyRecord(
            domain=self.name,
            document=PagesOnlySource(
                document_id=document_id,
                page_count=len(pages),
                has_text_layer=has_text_layer,
                uploaded_by=uploaded_by,
            ),
            pages=list(pages),
        )

    def validate(self, record, *, expected, today: date, peers=None) -> list:
        return []

    def collect_signals(self, **facts) -> list:
        """How fully the pages were read (LC-02, LC-18, LC-21), and the run's OP-3."""
        hits = signals.page_hits(
            capped_pages=facts.get("capped_pages", ()),
            empty_pages=facts.get("empty_pages", ()),
            truncated_pages=facts.get("truncated_pages", ()),
            marker_pages=facts.get("marker_pages", ()),
        )
        return hits + signals.run_hits(
            breaker_switches=facts.get("breaker_switches", ())
        )

    def apply_signals(self, record, hits) -> None:
        """The document low confidence with its reasons, or validated."""
        signals.mark({None: record.document.provenance}, hits)

    def in_doubt(self, record) -> bool:
        return False

    def render(self, record, *, parsed: bool) -> str:
        return pages_html(record, reasons=_reasons(record))

    def load_record(self, data) -> PagesOnlyRecord:
        return PagesOnlyRecord.model_validate(dict(data))

    def apply_review(self, data, review, *, today=None):
        raise NotRead(f"{self.name} documents have no values to review")

    def print_page(self, record, *, status, version, printed_at) -> str:
        return pages_html(record, reasons=_reasons(record))

    def schema_files(self) -> dict[str, dict]:
        return {}

    def output_schemas(self) -> dict[str, dict]:
        return {}

    def case_expectation(self, cur, owner_id):
        return None

    def reviewed_page(self, view) -> str:
        return pages_html(view, reasons=_reasons(view))

    def stored_record(self, data):
        return PagesOnlyRecord.model_validate(dict(data))

    def folder_expectation(self, cur, folder_id):
        return None

    def case_peers(self, records) -> None:
        return None

    def mcp_tools(self):
        return None

    # --- identifiers masked in what leaves the stores -----------------
    def expected_identifiers(self, state) -> list:
        """
        Whoever any pack would expect the document to be for: before routing
        no pack has read it, so what each would mask is masked.
        """
        import domains

        return [
            found
            for pack in domains.packs().values()
            for found in pack.expected_identifiers(state)
        ]

    def printed_identifiers(self, holder) -> list:
        return []

    def holder_identifiers(self, holder) -> list:
        return []


STAND_INS = {OTHER: PagesOnly(OTHER), UNDECIDED: PagesOnly(UNDECIDED)}
