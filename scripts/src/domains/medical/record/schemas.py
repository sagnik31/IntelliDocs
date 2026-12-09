"""
The medical pack's JSON schemas: the classify and parse steps' `format`
and the stored record's schema. The shared helpers and the command that
writes every pack's files are in record/schemas.py.
"""

from record.common import SCHEMA_VERSION
from record.schemas import SCHEMA_DIR, inline_refs, model_format, strip_titles
from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import PARSE_MODELS, ClassifierOutput, DocumentType

__all__ = [
    "SCHEMA_DIR",
    "classifier_schema",
    "inline_refs",
    "model_format",
    "output_schemas",
    "parse_output_schema",
    "record_schema",
    "schema_files",
    "strip_titles",
]


def classifier_schema() -> dict:
    return model_format(ClassifierOutput)


def parse_output_schema(document_type: DocumentType | str) -> dict:
    """The parse step's output schema for one document type."""
    document_type = DocumentType(document_type)
    model = PARSE_MODELS.get(document_type)
    if model is None:
        raise ValueError(f"documents of type {document_type.value} are not parsed")
    return model_format(model)


def output_schemas() -> dict[str, dict]:
    """Every structured-output schema the models are sent, by step."""
    schemas = {"classify": classifier_schema()}
    for doc_type in sorted(PARSE_MODELS, key=lambda t: t.value):
        schemas[f"parse_{doc_type.value}"] = parse_output_schema(doc_type)
    return schemas


def record_schema() -> dict:
    """The stored record's schema, with shared definitions kept in $defs."""
    return DocumentRecord.model_json_schema()


def schema_files() -> dict[str, dict]:
    """File name -> schema, for the medical files under scripts/schemas/."""
    v = SCHEMA_VERSION
    files = {
        f"classify.v{v}.json": classifier_schema(),
        f"document_record.v{v}.json": record_schema(),
    }
    for document_type in PARSE_MODELS:
        files[f"parse_{document_type.value}.v{v}.json"] = parse_output_schema(
            document_type
        )
    return files
