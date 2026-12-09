"""
The invoice pack's JSON schemas: the classify and parse steps' `format`
and the stored record's schema, committed under scripts/schemas/ with
every pack's (record/schemas.py writes them).
"""

from domains.finance.record import InvoiceClassifierOutput, InvoiceParse, InvoiceRecord
from record.common import SCHEMA_VERSION
from record.schemas import model_format


def classifier_schema() -> dict:
    return model_format(InvoiceClassifierOutput)


def parse_output_schema(doc_type=None) -> dict:
    """The parse step's schema: the same for a tax invoice and a receipt."""
    return model_format(InvoiceParse)


def output_schemas() -> dict[str, dict]:
    """Every structured-output schema the models are sent, by step."""
    return {"classify": classifier_schema(), "parse_invoice": parse_output_schema()}


def record_schema() -> dict:
    return InvoiceRecord.model_json_schema()


def schema_files() -> dict[str, dict]:
    v = SCHEMA_VERSION
    return {
        f"classify_invoice.v{v}.json": classifier_schema(),
        f"parse_invoice.v{v}.json": parse_output_schema(),
        f"invoice_record.v{v}.json": record_schema(),
    }
