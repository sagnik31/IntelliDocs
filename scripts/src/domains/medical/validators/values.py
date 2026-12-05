"""
Validators 3, 4 and 7: units and ranges (with the range-bound check),
printed against computed flags, and dates. They check what the document
says, so what they find is a flag for a clinician, not something a
re-parse can fix.
"""

import re

from datetime import date

from domains.medical.derive.dates import parse_date
from domains.medical.derive.numbers import (
    OFF_SCALE_FACTOR,
    has_digits,
    off_scale,
    parse_number,
    parse_range,
    same_unit,
)
from domains.medical.derive.units import convertible, lookup_analyte
from domains.medical.record.document import ComputedFlag, DateSource, DocumentRecord
from domains.medical.record.printed import DocumentType
from domains.medical.validators.findings import Finding, Severity, Validator
from domains.medical.validators.text import cited_lines, contains, normalise


# -------------------------------------------------------------------
# 3: units and reference ranges
# -------------------------------------------------------------------
def check_units_ranges(record: DocumentRecord) -> list[Finding]:
    findings = []

    def add(severity, message, o, field):
        findings.append(Finding(
            validator=Validator.UNITS_RANGES, severity=severity, message=message,
            item_id=o.id, field=field, page=o.printed.citation.page,
            lines=[o.printed.citation.first_line]))  # fmt: skip

    for o in record.observations:
        p = o.printed
        for n, text in enumerate(p.reference_ranges):
            field = f"reference_ranges[{n}]"
            r = parse_range(text)
            if not r.parsed:
                if has_digits(text):
                    add(Severity.INFO, f"range {text!r} could not be read, so no "
                        "flag is computed from it", o, field)  # fmt: skip
                continue
            if r.low is not None and r.high is not None and r.low > r.high:
                add(Severity.FLAG, f"range {text!r} has its low bound above its high "
                    "bound", o, field)  # fmt: skip
            if (
                r.unit is not None
                and p.unit is not None
                and not same_unit(r.unit, p.unit)
            ):
                add(Severity.FLAG, f"range {text!r} is in {r.unit!r} but the value is "
                    f"in {p.unit!r}", o, field)  # fmt: skip
            if off_scale(parse_number(p.value_text), r):
                add(Severity.FLAG, f"the value is {OFF_SCALE_FACTOR} times or more "
                    f"outside range {text!r}, which prints no unit: the two may be "
                    "at different scales, so no flag is computed", o, field)  # fmt: skip

        analyte = lookup_analyte(p.test_name)
        if analyte is not None and p.unit is not None:
            fits = convertible(p.unit, analyte)
            if fits is None:
                add(Severity.INFO, f"unit {p.unit!r} is not in the unit table, so the "
                    "value is not converted", o, "unit")  # fmt: skip
            elif not fits:
                add(Severity.FLAG, f"unit {p.unit!r} does not fit {p.test_name} "
                    f"(expected a unit like {analyte.unit!r})", o, "unit")  # fmt: skip
    return findings


# -------------------------------------------------------------------
# 3b: a value read from its own range
# -------------------------------------------------------------------
# A number in a range's text: "15 - 40", "< 150", "Up to 1,50,000".
_BOUND = re.compile(r"\d[\d,]*(?:\.\d+)?")


def check_range_bounds(record: DocumentRecord) -> list[Finding]:
    """
    A result whose value is one of its own printed range bounds, while its
    row prints that number nowhere but inside the range, was most likely
    read from the range, not from the result cell: validators 1 and 2 pass
    it (the number is on the line), and only a printed flag could catch it.
    A value that really equals a bound ("40" with "15 - 40") is printed in
    its own cell as well, so it isn't flagged. A flag, not an error: a
    clinician reads the row, since a re-parse would read it the same way.
    """
    findings = []
    for o in record.observations:
        p = o.printed
        if not p.reference_ranges or parse_number(p.value_text) is None:
            continue
        value = normalise(p.value_text)
        bounds = {b for r in p.reference_ranges for b in _BOUND.findall(normalise(r))}
        if value not in bounds:
            continue
        lines = cited_lines(record, p.citation)
        if lines is None:  # validator 1 reports the citation
            continue
        rest = normalise(" ".join(lines))
        for part in (*p.reference_ranges, p.test_name, p.unit):
            if part:
                rest = rest.replace(normalise(part), " ", 1)
        if not contains(rest, value):
            findings.append(Finding(
                validator=Validator.RANGE_BOUND, severity=Severity.FLAG,
                message=f"value_text {p.value_text!r} is a bound of its own "
                        "reference range and is printed nowhere else on its row: "
                        "it may have been read from the range",
                item_id=o.id, field="value_text", page=p.citation.page,
                lines=[p.citation.first_line]))  # fmt: skip
    return findings


# -------------------------------------------------------------------
# 4: printed flag against computed flag; the document is never corrected,
# a disagreement goes to a clinician (see docs/adr/0003-printed-and-derived-values.md)
# -------------------------------------------------------------------
ABNORMAL = "abnormal"  # a printed flag with no direction, such as "*"
PRINTED_FLAGS = {
    "h": ComputedFlag.HIGH, "high": ComputedFlag.HIGH, "hh": ComputedFlag.HIGH,
    "↑": ComputedFlag.HIGH, "critical high": ComputedFlag.HIGH,
    "l": ComputedFlag.LOW, "low": ComputedFlag.LOW, "ll": ComputedFlag.LOW,
    "↓": ComputedFlag.LOW, "critical low": ComputedFlag.LOW,
    "n": ComputedFlag.NORMAL, "normal": ComputedFlag.NORMAL,
    "*": ABNORMAL, "a": ABNORMAL, "abnormal": ABNORMAL, "critical": ABNORMAL,
}  # fmt: skip


def read_printed_flag(text: str | None):
    """A printed flag's direction; None when nothing is printed, "" when unknown."""
    if text is None:
        return None
    key = " ".join(text.casefold().split())
    if key in PRINTED_FLAGS:
        return PRINTED_FLAGS[key]
    if len(key) > 1 and key.rstrip("*") in PRINTED_FLAGS:  # "H*"
        return PRINTED_FLAGS[key.rstrip("*")]
    return ""


def check_flag_agreement(record: DocumentRecord) -> list[Finding]:
    """
    The document is never corrected: a disagreement keeps both flags and
    goes to a clinician. Nothing is compared without a computed flag.
    """
    findings = []
    for o in record.observations:
        computed = o.derived.flag_computed
        if computed is None:
            continue
        printed = read_printed_flag(o.printed.flag_printed)
        message = None
        severity = Severity.FLAG
        if printed == "":
            severity = Severity.INFO
            message = (
                f"printed flag {o.printed.flag_printed!r} is not one this check knows"
            )
        elif printed is None:
            if computed is not ComputedFlag.NORMAL:
                message = f"the value is {computed.value} for its range, but no flag is printed"
        elif printed == ABNORMAL:
            if computed is ComputedFlag.NORMAL:
                message = (f"flag {o.printed.flag_printed!r} is printed, but the value "
                           "is within its range")  # fmt: skip
        elif printed is not computed:
            message = (f"flag {o.printed.flag_printed!r} is printed, but the value is "
                       f"{computed.value} for its range")  # fmt: skip
        if message:
            findings.append(Finding(
                validator=Validator.FLAG_AGREEMENT, severity=severity, message=message,
                item_id=o.id, field="flag_printed", page=o.printed.citation.page,
                lines=[o.printed.citation.first_line],
                details={"printed": o.printed.flag_printed or "",
                         "computed": computed.value}))  # fmt: skip
    return findings


# -------------------------------------------------------------------
# 7: dates
# -------------------------------------------------------------------
def check_dates(record: DocumentRecord, today: date | None = None) -> list[Finding]:
    """Printed dates are real, not in the future, and collection <= report."""
    today = today or date.today()
    findings = []

    def add(message, item_id, field, printed):
        findings.append(Finding(
            validator=Validator.DATES, severity=Severity.FLAG, message=message,
            item_id=item_id, field=field, page=printed.citation.page,
            lines=[printed.citation.first_line]))  # fmt: skip

    details = record.document.printed
    read = {}
    for field in ("report_date", "collection_date", "prescription_date"):
        printed = getattr(details, field)
        if printed is None:
            continue
        on = parse_date(printed.text)
        if on is None:
            add(f"{field} {printed.text!r} is not a date that can be read (day "
                "first, four-digit year)", "document", field, printed)  # fmt: skip
        elif on > today:
            add(
                f"{field} {printed.text!r} is in the future", "document", field, printed
            )
        elif on.year < 1900:
            add(f"{field} {printed.text!r} is before 1900", "document", field, printed)
        read[field] = on

    # A prescription has its own date; another document's may be printed on
    # it, and never dates it, so one with only such a date is undated.
    derived = record.document.derived
    other = next(
        (f for f in ("report_date", "collection_date") if getattr(details, f)), None
    )
    if (
        record.document.type is DocumentType.PRESCRIPTION
        and derived.date_source is not DateSource.PRESCRIPTION_DATE
        and other is not None
    ):
        add(f"the prescription has a {other} but no date of its own read, so "
            "it is undated", "document", other, getattr(details, other))  # fmt: skip

    collected, reported = read.get("collection_date"), read.get("report_date")
    if collected and reported and collected > reported:
        add(f"collected on {collected.isoformat()}, after the report date "
            f"{reported.isoformat()}", "document", "collection_date",
            details.collection_date)  # fmt: skip

    patient = record.patient.printed if record.patient else None
    if patient is not None and patient.date_of_birth is not None:
        born = parse_date(patient.date_of_birth.text)
        latest = record.document.derived.document_date or today
        if born is None:
            add(f"date of birth {patient.date_of_birth.text!r} is not a date that "
                "can be read", "patient", "date_of_birth", patient.date_of_birth)  # fmt: skip
        elif born > latest:
            add(f"date of birth {born.isoformat()} is after the document's date",
                "patient", "date_of_birth", patient.date_of_birth)  # fmt: skip
    return findings
