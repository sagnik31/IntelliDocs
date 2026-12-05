"""
The trend line code adds to an answer: when an answer cites one test's
results in two or more dated documents, code says which way it moved, from
the oldest cited value to the latest, beneath the model's text:

    Haemoglobin rose from 10.4 g/dL (14 Jun 2024) to 11.9 g/dL
    (12 Apr 2025), worked out by code from the cited results.

A direction is a derived value, so the model never decides it
(docs/adr/0003-printed-and-derived-values.md): it reads and cites the
values, and code compares them. The values are the record's, at the lines
the answer cites, as printed (and as corrected, when a clinician
corrected one); a result only counts when what is printed is a plain
number ("11.2", not "<5" or "12-14") and its document has a date. A test is one
analyte across documents (or one printed name, when no analyte is known).
Nothing is said when the units differ, two results share a date, or a
document holds the test twice in the cited lines, since the comparison
would need a choice code can't make. The line cites nothing, so it adds no
chip. See docs/adr/0017-questions-on-a-patients-records.md.
"""

import re
from datetime import date

from domains.medical.chat.citations import items_at
from domains.medical.chat.scope import Scope
from domains.medical.record.document import Observation
from tools.answers import citations_in

NOTE = "worked out by code from the cited results"
_PLAIN = re.compile(r"-?\d+(?:\.\d+)?")


def _number(o: Observation) -> float | None:
    text = o.printed.value_text.strip()
    return float(text) if _PLAIN.fullmatch(text) else None


def _key(o: Observation) -> str:
    return (
        o.derived.analyte or "name:" + " ".join(o.printed.test_name.split()).casefold()
    )


def _unit(o: Observation) -> str:
    return " ".join((o.printed.unit or "").split()).casefold()


def _day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def _shown(o: Observation) -> str:
    unit = f" {o.printed.unit.strip()}" if o.printed.unit else ""
    return f"{o.printed.value_text.strip()}{unit}"


def lines(answer: str, scope: Scope) -> list[str]:
    """One trend line per test the answer cites in two or more dated
    documents, in the order the answer first cites the test."""
    # test -> document id -> (date, observations cited there)
    found: dict[str, dict[str, tuple[date | None, list[Observation]]]] = {}
    for cite in citations_in(answer):
        doc = scope.document(cite.target) if cite.kind == "document" else None
        if doc is None:
            continue
        for item in items_at(doc, cite):
            if isinstance(item, Observation):
                per_doc = found.setdefault(_key(item), {})
                _, cited = per_doc.setdefault(doc.document_id, (doc.date, []))
                if item not in cited:
                    cited.append(item)
    out = []
    for per_doc in found.values():
        if len(per_doc) < 2:
            continue
        points = []
        for day, cited in per_doc.values():
            if day is None or len(cited) != 1 or _number(cited[0]) is None:
                points = []
                break
            points.append((day, cited[0]))
        if not points or len({_unit(o) for _, o in points}) != 1:
            continue
        points.sort(key=lambda p: p[0])
        if len({d for d, _ in points}) != len(points):
            continue
        (d0, first), (d1, last) = points[0], points[-1]
        a, b = _number(first), _number(last)
        moved = "rose" if b > a else "fell" if b < a else "was unchanged"
        name = " ".join(last.printed.test_name.split())
        out.append(
            f"{name} {moved} from {_shown(first)} ({_day(d0)}) to "
            f"{_shown(last)} ({_day(d1)}), {NOTE}."
        )
    return out
