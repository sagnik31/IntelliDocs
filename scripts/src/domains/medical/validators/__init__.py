"""
The validators (see docs/adr/0004-deterministic-checks-decide-routing.md): deterministic checks of a built record,
never the model. Each returns findings (findings.py) for the pipeline to
store per run and route on: errors go to repair, flags to a clinician,
info to the review screen.

- source.py: 1 values on their cited lines, 2 values in the PDF text layer
- values.py: 3 units and ranges, 3b a value read from its own range,
  4 printed vs computed flag, 7 dates
- layout.py: 5 remark placement, 6 medicine coverage, 6b results-table
  rows without a result, 8 unused lines
- patient.py: 9 printed patient vs the patient uploaded to
- duplicates.py: 10 an item read twice from the same lines
- placement.py: 11 a printed part in the wrong field, 12 a result
  read from a table's header or separator row
"""

from datetime import date

from domains.medical.record.document import DocumentRecord
from domains.medical.record.printed import PARSE_MODELS
from domains.medical.validators.duplicates import check_duplicates
from domains.medical.validators.findings import Finding, Severity, Validator
from domains.medical.validators.layout import (
    check_coverage,
    check_medicine_coverage,
    check_remark_placement,
    check_result_coverage,
)
from domains.medical.validators.patient import ExpectedPatient, check_patient_match
from domains.medical.validators.placement import (
    check_field_placement,
    check_header_rows,
)
from domains.medical.validators.source import check_source_text, check_text_layer
from domains.medical.validators.values import (
    check_dates,
    check_flag_agreement,
    check_range_bounds,
    check_units_ranges,
)

__all__ = [
    "ExpectedPatient",
    "Finding",
    "Severity",
    "Validator",
    "validate",
]


def validate(
    record: DocumentRecord,
    *,
    expected_patient: ExpectedPatient | None = None,
    today: date | None = None,
) -> list[Finding]:
    """
    Every validator, in the order they are numbered. A document of a type
    that isn't parsed (other) has nothing to check.
    """
    if record.document.type not in PARSE_MODELS:
        return []
    return [
        *check_source_text(record),
        *check_text_layer(record),
        *check_units_ranges(record),
        *check_range_bounds(record),
        *check_flag_agreement(record),
        *check_remark_placement(record),
        *check_medicine_coverage(record),
        *check_result_coverage(record),
        *check_dates(record, today),
        *check_coverage(record),
        *check_patient_match(record, expected_patient),
        *check_duplicates(record),
        *check_field_placement(record),
        *check_header_rows(record),
    ]
