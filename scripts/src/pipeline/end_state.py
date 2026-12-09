"""
A document's end state, read from its stored record: `needs_review` when
any holder (the document, an item, a header part) carries a routing
signal's reason, whether still flagged or reviewed and waiting for a
sign-off, else `checks_passed`. The run's finish, a person resolving one
signal (`/internal/resolve`) and a re-check after a correction or a move
all use it, so the rule is written once. A run never ends `verified`: only
a person's sign-off does (docs/adr/0013-model-choice-after-the-first-live-evals.md).

`resolve` takes one signal's reasons off a record, as a person's decision
does (confirming a domain the embedding model chose, moving a document out
of Unassigned). See docs/adr/0004-deterministic-checks-decide-routing.md and
docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

from __future__ import annotations

import re

from observability.provenance import holders
from record.common import ItemStatus

CHECKS_PASSED, NEEDS_REVIEW = "checks_passed", "needs_review"

_SIGNAL = re.compile(r"^([A-Z]+-(?:I)?\d+)\b")


def signal_of(reason: str) -> str | None:
    """The signal id a stored reason starts with ("LC-30: ..." -> LC-30)."""
    m = _SIGNAL.match(reason)
    return m.group(1) if m else None


def end_state(record) -> str:
    """The status a record's signals give the document."""
    for _, holder in holders(record):
        p = holder.provenance
        if p is not None and p.low_confidence_reasons:
            return NEEDS_REVIEW
    return CHECKS_PASSED


def signals_held(record) -> set[str]:
    """Every signal id whose reason a holder of the record carries."""
    found = set()
    for _, holder in holders(record):
        p = holder.provenance
        for reason in p.low_confidence_reasons if p is not None else ():
            if (sid := signal_of(reason)) is not None:
                found.add(sid)
    return found


def resolve(record, signal_id: str) -> int:
    """
    Take `signal_id`'s reasons off every holder of `record` (in place). A
    holder left with no reason and still flagged becomes validated; a
    reviewed one stays reviewed. Returns how many holders changed; raises
    ValueError when the record holds no such signal.
    """
    changed = 0
    for _, holder in holders(record):
        p = holder.provenance
        if p is None:
            continue
        kept = [r for r in p.low_confidence_reasons if signal_of(r) != signal_id]
        if len(kept) == len(p.low_confidence_reasons):
            continue
        changed += 1
        if not kept and p.status is ItemStatus.LOW_CONFIDENCE:
            # Assignment validates nothing; the holder is consistent once
            # both fields are set.
            p.status = ItemStatus.VALIDATED
        p.low_confidence_reasons = kept
    if changed == 0:
        raise ValueError(f"the record holds no {signal_id}")
    return changed
