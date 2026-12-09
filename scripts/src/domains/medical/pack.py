"""
The medical pack: lab reports and prescriptions, read for a patient. See
docs/adr/0018-domain-packs.md.

It hands the core the medical code as it always ran: the classify rule
(domains/medical/classify.py), the record and its schemas (record/),
derived values (derive/), the validators (validators/), the signals that
are medical rules, and the document page (views/). A case of this pack is
a patient, and everything a person sees of it says "patient".
"""

from datetime import date
from pathlib import Path

import config
from domains.medical.chat import CHAT
from domains.medical.summary.job import SUMMARY
from domains.medical import classify as rules
from domains.medical.derive import build_record
from domains.medical.record.printed import (
    PARSE_MODELS,
    ClassifierOutput,
    DocumentType,
)
from domains.medical.record import schemas
from domains.medical.validators import validate as run_validators
from domains.medical.views.document import document_html
from domains.medical import parts, routing, signals
from domains.medical.record.review import wrong_patient
from domains.medical.filing import FILING

PROMPT_DIR = Path(config.RESOURCE_DIR) / "prompt" / "medical"
ROUTING_DIR = Path(config.RESOURCE_DIR) / "routing" / "medical"


class MedicalPack:
    name = "medical"
    # Changes when the pack's rules change; stored with every run.
    version = "medical-1"
    chat = CHAT
    summary = SUMMARY
    signal_rows = signals.SIGNALS
    # The record's item groups, with the kind each item is listed as.
    item_groups = {
        "observations": "lab_result",
        "medications": "medicine",
        "conditions": "condition",
        "remarks": "remark",
        "vitals": "vital",
        "allergies": "allergy",
        "procedures": "procedure",
        "encounters": "encounter",
        "imaging_findings": "imaging_finding",
    }
    document_types = DocumentType
    other_type = DocumentType.OTHER
    routing_examples = ROUTING_DIR
    filing = FILING
    context_checks = signals.CONTEXT
    org_views: dict = {}
    prompt_files = {
        "classify_document": PROMPT_DIR / "classify_document.txt",
        "parse_lab_report": PROMPT_DIR / "parse_lab_report.txt",
        "parse_prescription": PROMPT_DIR / "parse_prescription.txt",
        "repair_parse": PROMPT_DIR / "repair_parse.txt",
        "summary_overview": PROMPT_DIR / "summary_overview.txt",
        "chat_system": PROMPT_DIR / "chat_system.txt",
    }
    classify_prompt = "classify_document"
    repair_prompt = "repair_parse"
    parse_prompts = {
        DocumentType.LAB_REPORT: "parse_lab_report",
        DocumentType.PRESCRIPTION: "parse_prescription",
    }
    parse_models = PARSE_MODELS

    # --- classify ----------------------------------------------------
    def classifier_schema(self) -> dict:
        return schemas.classifier_schema()

    def classifier_label(self, reply: str) -> DocumentType:
        return DocumentType(ClassifierOutput.model_validate_json(reply).document_type)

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
        return parts.plan(pages, doc_type)

    def merge_parts(self, parses):
        return parts.merge(parses)

    def kept_conflicts(self, earlier, parses):
        return parts.kept_conflicts(earlier, parses)

    # --- record, checks, signals, pages ------------------------------
    def build_record(self, **kwargs):
        return build_record(**kwargs)

    def validate(self, record, *, expected, today: date, peers=None):
        return run_validators(record, expected_patient=expected, today=today)

    def in_doubt(self, record) -> bool:
        return wrong_patient(record)

    def mcp_tools(self):
        """The pack's MCP server tools (imported on first use)."""
        from domains.medical.mcp import MCP

        return MCP

    def collect_signals(self, **facts):
        return signals.collect(**facts)

    def apply_signals(self, record, hits) -> None:
        signals.apply(record, hits)

    def render(self, record, *, parsed: bool) -> str:
        return document_html(record, parsed=parsed)

    def load_record(self, data):
        from domains.medical.record.document import DocumentRecord
        from domains.medical.record.review import reviewed_view

        return reviewed_view(DocumentRecord.model_validate(data))

    def apply_review(self, data, review, *, today=None):
        from domains.medical.record.document import DocumentRecord
        from domains.medical.record.review import apply_review, reviewed_view
        from record.review import ReviewOutcome, finding_dicts

        result = apply_review(DocumentRecord.model_validate(data), review, today=today)
        view = reviewed_view(result.record)
        # The date the documents list shows once the document's own details
        # carry corrections: computed here, as only code computes dates. See
        # docs/adr/0003-printed-and-derived-values.md.
        on = view.document.derived.document_date
        return ReviewOutcome(
            record=result.record.model_dump(mode="json"),
            html=self.reviewed_page(view),
            findings=finding_dicts(result.findings),
            signals=result.signals,
            original=result.original,
            flagged=result.flagged,
            document_date=on.isoformat() if on else None,
            document_date_reviewed=bool(result.record.document.corrections),
        )

    def print_page(self, record, *, status, version, printed_at) -> str:
        from domains.medical.views.print_layout import document_print_html

        return document_print_html(
            record,
            parsed=record.patient is not None,
            status=status,
            version=version,
            printed_at=printed_at,
        )

    def schema_files(self) -> dict[str, dict]:
        return schemas.schema_files()

    def output_schemas(self) -> dict[str, dict]:
        return schemas.output_schemas()

    def case_expectation(self, cur, owner_id):
        """The patient record, which the patient-match check compares the
        printed details with (name, sex, date of birth or age, and MRN)."""
        from domains.medical.validators import ExpectedPatient

        cur.execute(
            "SELECT full_name, sex, date_of_birth, age_years, mrn"
            " FROM patients WHERE id = %s",
            (owner_id,),
        )
        row = cur.fetchone() or (None,) * 5
        name, sex, born, age, mrn = row
        return ExpectedPatient(
            name=name, sex=sex, date_of_birth=born, age_years=age, mrn=mrn
        )

    def reviewed_page(self, view) -> str:
        return document_html(view, parsed=view.patient is not None)

    def stored_record(self, data):
        from domains.medical.record.document import DocumentRecord

        return DocumentRecord.model_validate(data)

    def folder_expectation(self, cur, folder_id):
        """The patient folder's details, which the patient-match check
        compares the printed details with, as a patient record's are."""
        from domains.medical.validators import ExpectedPatient

        cur.execute(
            "SELECT name, sex, date_of_birth, age_years, mrn"
            " FROM folders WHERE id = %s AND domain = 'medical'",
            (folder_id,),
        )
        row = cur.fetchone() or (None,) * 5
        name, sex, born, age, mrn = row
        return ExpectedPatient(
            name=name, sex=sex, date_of_birth=born, age_years=age, mrn=mrn
        )

    def case_peers(self, records) -> None:
        # A patient's documents are compared by the patient-match check,
        # against the patient record, not with each other.
        return None

    # --- identifiers -------------------------------------------------
    def expected_identifiers(self, state) -> list:
        """The uploader and the expected patient's name, MRN and date of birth."""
        expected = state.get("expected_patient")
        dob = getattr(expected, "date_of_birth", None)
        return [
            state.get("uploaded_by"),
            getattr(expected, "name", None),
            getattr(expected, "mrn", None),
            *(
                (dob.isoformat(), dob.strftime("%d/%m/%Y"), dob.strftime("%d-%m-%Y"))
                if dob
                else ()
            ),
        ]

    def printed_identifiers(self, patient) -> list:
        """The patient's name, ID and date of birth as printed (parsed or stored)."""
        if patient is None:
            return []
        printed = getattr(patient, "printed", patient)  # a record item or a parse
        return [
            getattr(getattr(printed, name, None), "text", None)
            for name in ("name", "patient_id", "date_of_birth")
        ]

    def holder_identifiers(self, holder) -> list:
        """The identifiers printed in a record or parse (its patient)."""
        return self.printed_identifiers(getattr(holder, "patient", None))


PACK = MedicalPack()
