"""
The parts of a person's review of a stored record that every pack shares:
the request, its errors, the result, the signal ids of an item's reasons
and the rule for signals a review must acknowledge by name. Each pack says
what can be reviewed in its record and which checks a corrected value goes
through. See docs/adr/0011-clinician-review.md and
docs/adr/0018-domain-packs.md.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from pydantic import BaseModel

from record.common import Correction, ItemStatus, Provenance, Strict

MAX_VALUE_CHARS = 500
MAX_NOTE_CHARS = 1000

_SIGNAL = re.compile(r"^(LC-(?:I)?\d+)\b")


class ReviewError(ValueError):
    """The review can't be applied. The message names ids and fields only."""


class ReviewAction(str, Enum):
    CONFIRM = "confirm"  # the reading is right as it is
    CORRECT = "correct"  # one field's right value is entered


class ReviewRequest(Strict):
    action: ReviewAction
    item_id: str  # an item id, or a header part's name ("document", ...)
    field: str | None = (
        None  # for a correction: e.g. value_text, or a list field and index
    )
    value: str | None = None  # for a correction: the right value
    note: str | None = None
    # Signal ids the reviewer acknowledges by name (the pack's list).
    acknowledge: list[str] = []
    reviewer: str  # the reviewer's name, as the pages show it
    at: datetime


@dataclass(frozen=True)
class ReviewResult:
    record: BaseModel  # the stored record with the review added
    findings: list  # the checks on a corrected value, for this item
    signals: list[str]  # the item's low-confidence signal ids before review
    original: str | None  # the model's reading of the corrected field
    flagged: int  # holders still low confidence after this review


@dataclass(frozen=True)
class ReviewOutcome:
    """What the AI service returns for one review, whatever the pack."""

    record: dict  # the stored record with the review added, as JSON
    html: str  # the document's page, built again from the reviewed view
    findings: list[dict]  # validator, severity, field, message
    signals: list[str]
    original: str | None
    flagged: int
    document_date: str | None  # the reviewed view's date, ISO
    document_date_reviewed: bool  # whether that date comes from a correction


def signal_ids(reasons: list[str]) -> list[str]:
    """The distinct signal ids ("LC-04", ...) of a list of reasons, in order."""
    out = []
    for reason in reasons:
        m = _SIGNAL.match(reason)
        if m and m[1] not in out:
            out.append(m[1])
    return out


def latest_correction(holder, field: str | None = None) -> Correction | None:
    """The holder's latest correction (of one field, when given)."""
    for c in reversed(getattr(holder, "corrections", [])):
        if field is None or c.field == field:
            return c
    return None


def check_acknowledged(
    request: ReviewRequest,
    signals: list[str],
    provenance: Provenance,
    by_name: tuple[str, ...],
) -> None:
    """
    Raise ReviewError unless the review acknowledges each signal of the
    item that must be acknowledged by name (`by_name`), while the item
    still awaits review, and acknowledges nothing else.
    """
    stray = [s for s in request.acknowledge if s not in signals]
    if stray:
        raise ReviewError(f"{', '.join(stray)} is not a reason on {request.item_id!r}")
    if provenance.status is not ItemStatus.LOW_CONFIDENCE:
        return  # acknowledged when it was first reviewed
    accepted = provenance.prior_review.accepted if provenance.prior_review else ()
    missing = [
        s
        for s in signals
        if s in by_name and s not in accepted and s not in request.acknowledge
    ]
    if missing:
        raise ReviewError(
            f"{', '.join(missing)} must be acknowledged before {request.item_id!r} "
            "is reviewed"
        )


def checked_note(request: ReviewRequest) -> str | None:
    note = (request.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE_CHARS:
        raise ReviewError(f"the note is longer than {MAX_NOTE_CHARS} characters")
    return note


def checked_value(request: ReviewRequest) -> str:
    """A correction's value, trimmed; ReviewError when missing or too long."""
    value = (request.value or "").strip()
    if not value:
        raise ReviewError("a correction needs the right value")
    if len(value) > MAX_VALUE_CHARS:
        raise ReviewError(f"the value is longer than {MAX_VALUE_CHARS} characters")
    return value


def finding_dicts(findings) -> list[dict]:
    """Findings as the API stores and shows them."""
    return [
        {
            "validator": f.validator.value,
            "severity": f.severity.value,
            "field": f.field,
            "message": f.message,
        }
        for f in findings
    ]
