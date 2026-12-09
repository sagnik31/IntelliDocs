"""
The invoice pack: tax invoices and receipts, read for a folder. See
docs/adr/0018-domain-packs.md.

It hands the core its classify rule (classify.py), the parse schema and
record (record.py), the parts plan and merge (parts.py), the record built
by code (build.py, derive.py), the checks (validators.py), the signals
those checks raise (signals.py) and the invoice page (views.py). A case of
this pack is a folder of invoices and receipts.
"""

from datetime import date
from pathlib import Path

import config
from domains.finance.chat import CHAT
from domains.finance.summary.build import SUMMARY
from domains.finance import classify as rules
from domains.finance import parts, review, routing, schemas, signals, spend, validators
from domains.finance.build import build_record
from domains.finance.record import (
    PARSE_MODELS,
    InvoiceClassifierOutput,
    InvoiceRecord,
    InvoiceType,
)
from domains.finance.validators import validate as run_validators
from domains.finance.views import document_html, document_print_html
from record.review import ReviewOutcome, finding_dicts
from domains.finance.filing import FILING

PROMPT_DIR = Path(config.RESOURCE_DIR) / "prompt" / "finance"
ROUTING_DIR = Path(config.RESOURCE_DIR) / "routing" / "finance"


def _parsed(record: InvoiceRecord) -> bool:
    """Whether the record holds parsed values (else its page shows the
    transcription)."""
    return bool(record.vendor or record.details or record.line_items)


class InvoicePack:
    name = "finance"
    # Changes when the pack's rules change; stored with every run.
    version = "finance-1"
    chat = CHAT
    summary = SUMMARY
    signal_rows = signals.SIGNALS
    # The record's item groups, with the kind each item is listed as.
    item_groups = {"line_items": "line_item"}
    document_types = InvoiceType
    other_type = InvoiceType.OTHER
    routing_examples = ROUTING_DIR
    filing = FILING
    context_checks = signals.CONTEXT
    org_views = spend.ORG_VIEWS
    prompt_files = {
        "classify_invoice": PROMPT_DIR / "classify_invoice.txt",
        "parse_invoice": PROMPT_DIR / "parse_invoice.txt",
        "repair_invoice": PROMPT_DIR / "repair_invoice.txt",
        "summary_folder_overview": PROMPT_DIR / "summary_overview.txt",
    }
    classify_prompt = "classify_invoice"
    repair_prompt = "repair_invoice"
    parse_prompts = {
        InvoiceType.TAX_INVOICE: "parse_invoice",
        InvoiceType.RECEIPT: "parse_invoice",
    }
    parse_models = PARSE_MODELS

    # --- classify ----------------------------------------------------
    def classifier_schema(self) -> dict:
        return schemas.classifier_schema()

    def classifier_label(self, reply: str) -> InvoiceType:
        return InvoiceType(
            InvoiceClassifierOutput.model_validate_json(reply).document_type
        )

    def keyword_check(self, text: str) -> rules.KeywordCheck:
        return rules.keyword_check(text)

    def decide(self, model, keywords) -> rules.Decision:
        return rules.decide(model, keywords)

    def disagree(self, model, keywords) -> bool:
        return rules.disagree(model, keywords)

    # --- route -------------------------------------------------------
    def routing_rules(self, text: str):
        return routing.routing_rules(text)

    # --- parse -------------------------------------------------------
    def parse_output_schema(self, doc_type) -> dict:
        return schemas.parse_output_schema(doc_type)

    def plan_parts(self, pages, doc_type):
        return parts.plan(pages)

    def merge_parts(self, parses):
        return parts.merge(parses)

    def kept_conflicts(self, earlier, parses):
        # The merge keeps the first part's party and invoice details; an
        # invoice's later pages repeat its header, so a difference there is
        # left to the checks on the values kept (source text, GSTIN).
        return []

    # --- record, checks, signals, pages ------------------------------
    def build_record(self, **kwargs):
        return build_record(**kwargs)

    def validate(self, record, *, expected, today: date, peers=None):
        return run_validators(record, today=today, peers=peers)

    def in_doubt(self, record) -> bool:
        # No finance check puts a whole invoice in doubt beyond its own items.
        return False

    def mcp_tools(self):
        """The pack's MCP server tools (imported on first use)."""
        from domains.finance.mcp import MCP

        return MCP

    def collect_signals(self, **facts):
        return signals.collect(**facts)

    def apply_signals(self, record, hits) -> None:
        signals.apply(record, hits)

    def render(self, record, *, parsed: bool) -> str:
        return document_html(record, parsed=parsed)

    def load_record(self, data):
        return review.reviewed_view(InvoiceRecord.model_validate(data))

    def apply_review(self, data, request, *, today=None):
        result = review.apply_review(
            InvoiceRecord.model_validate(data), request, today=today
        )
        view = review.reviewed_view(result.record)
        on = view.details.derived.invoice_date if view.details else None
        details = result.record.details
        return ReviewOutcome(
            record=result.record.model_dump(mode="json"),
            html=self.reviewed_page(view),
            findings=finding_dicts(result.findings),
            signals=result.signals,
            original=result.original,
            flagged=result.flagged,
            document_date=on.isoformat() if on else None,
            document_date_reviewed=bool(details and details.corrections),
        )

    def print_page(self, record, *, status, version, printed_at) -> str:
        return document_print_html(
            record,
            parsed=_parsed(record),
            status=status,
            version=version,
            printed_at=printed_at,
        )

    def schema_files(self) -> dict[str, dict]:
        return schemas.schema_files()

    def output_schemas(self) -> dict[str, dict]:
        return schemas.output_schemas()

    def case_expectation(self, cur, owner_id) -> None:
        """A folder expects no party of its invoices."""
        return None

    def reviewed_page(self, view) -> str:
        return document_html(view, parsed=_parsed(view))

    def stored_record(self, data):
        return InvoiceRecord.model_validate(data)

    def folder_expectation(self, cur, folder_id) -> None:
        """A vendor folder expects nothing of an invoice: the pack takes no
        hint."""
        return None

    def case_peers(self, records) -> list:
        """The folder's other invoices, for the duplicate check."""
        return [validators.peer_of(self.load_record(r)) for r in records]

    # --- identifiers -------------------------------------------------
    def expected_identifiers(self, state) -> list:
        """The uploader's name: a folder expects no party."""
        return [state.get("uploaded_by")]

    def printed_identifiers(self, party) -> list:
        """A party's name, GSTIN and address as printed (parsed or stored)."""
        if party is None:
            return []
        printed = getattr(party, "printed", party)
        return [
            getattr(getattr(printed, name, None), "text", None)
            for name in ("name", "gstin", "address")
        ]

    def holder_identifiers(self, holder) -> list:
        """The vendor's and buyer's identifiers in a record or parse."""
        return [
            *self.printed_identifiers(getattr(holder, "vendor", None)),
            *self.printed_identifiers(getattr(holder, "buyer", None)),
        ]


PACK = InvoicePack()
