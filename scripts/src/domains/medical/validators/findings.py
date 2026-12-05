"""
What a validator reports. Findings are stored per run, on the step that
ran the validators. They quote document text, so they are masked before
they are stored and never logged. See docs/adr/0004-deterministic-checks-decide-routing.md and docs/adr/0008-patient-data-protection.md.
"""

from enum import Enum

from record.common import Strict
from record.findings import Severity


class Validator(str, Enum):
    """The checks, numbered as in their ADR."""

    SOURCE_TEXT = "source_text"  # 1: each value is on its cited line
    TEXT_LAYER = "text_layer"  # 2: each value is in the PDF's own text
    UNITS_RANGES = "units_ranges"  # 3: units and ranges are consistent
    RANGE_BOUND = "range_bound"  # 3b: a value is not one of its own range's bounds
    FLAG_AGREEMENT = "flag_agreement"  # 4: printed flag vs computed flag
    REMARK_PLACEMENT = "remark_placement"  # 5: a remark sits by what it's on
    MEDICINE_COVERAGE = "medicine_coverage"  # 6: no medicine invented or dropped
    RESULT_COVERAGE = "result_coverage"  # 6b: no results-table row dropped
    DATES = "dates"  # 7: dates are real and in order
    COVERAGE = "coverage"  # 8: transcription lines no item uses
    PATIENT_MATCH = "patient_match"  # 9: printed patient vs uploaded-to patient
    DUPLICATES = "duplicates"  # 10: no item read twice
    FIELD_PLACEMENT = "field_placement"  # 11: each printed part in its field
    HEADER_ROW = "header_row"  # 12: no result read from a table header


class Finding(Strict):
    validator: Validator
    severity: Severity
    message: str
    item_id: str | None = None  # an item id, "patient" or "document"
    field: str | None = None  # e.g. value_text, reference_ranges[1]
    page: int | None = None
    lines: list[int] = []
    details: dict[str, str] = {}


__all__ = ["Finding", "Severity", "Validator"]
