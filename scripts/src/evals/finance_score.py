"""
Scoring a finance record against its answer key: the finance pack's eval
scoring (docs/finance.md, docs/adr/0018-domain-packs.md). Code only; no model.

A document scores on four things:

- **classification**: the type the run gave it is the key's;
- **fields**: every printed value the key holds (each party's, the
  invoice's details, each total and its printed rate, each line item's
  parts) read as the key has it, whitespace aside; a value the run read
  that the key doesn't hold is counted as extra;
- **findings**: the routing signals a document built to fail is expected
  to raise, against those it raised;
- **routing**: where the document ended (checks passed or needs review),
  against where it should.

A run reads a folder's documents one after another, and the duplicate
check (LC-48) compares a document only with the folder's documents read
before it, as the app does. So of a pair printing the same vendor and
number, only the later one is expected to raise LC-48; the earlier one is
expected to end as if it had no twin (`expected_outcome`).

Scores hold ids and field names, never values.
"""

import re
from dataclasses import asdict, dataclass, field

from domains.finance.record import InvoiceRecord
from domains.finance.validators import check_duplicates, peer_of, printed_values

DUPLICATE = "LC-48"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def values_of(record: InvoiceRecord | None) -> dict[tuple[str, str], str]:
    """Every printed value of a record by (item id, field), whitespace folded."""
    if record is None:
        return {}
    return {(i, f): _norm(t) for i, f, _, t in printed_values(record)}


@dataclass
class FieldError:
    item_id: str
    field: str
    kind: str  # "wrong", "missing" or "extra"


@dataclass
class FinanceScore:
    document_id: str
    type_expected: str
    type_got: str | None
    fields_correct: int = 0
    fields_expected: int = 0
    fields_extra: int = 0
    lines_expected: int = 0
    lines_got: int = 0
    errors: list[FieldError] = field(default_factory=list)

    @property
    def type_correct(self) -> bool:
        return self.type_got == self.type_expected

    def as_dict(self) -> dict:
        return {**asdict(self), "type_correct": self.type_correct}


def score_record(record: InvoiceRecord | None, key: InvoiceRecord) -> FinanceScore:
    """A run's record (None when the run made none) against its key."""
    score = FinanceScore(
        document_id=key.document.document_id,
        type_expected=key.document.type.value,
        type_got=record.document.type.value if record is not None else None,
        lines_expected=len(key.line_items),
        lines_got=len(record.line_items) if record is not None else 0,
    )
    want, got = values_of(key), values_of(record)
    for where, text in want.items():
        score.fields_expected += 1
        if got.get(where) == text:
            score.fields_correct += 1
        else:
            kind = "missing" if where not in got else "wrong"
            score.errors.append(FieldError(*where, kind))
    for where in got.keys() - want.keys():
        score.fields_extra += 1
        score.errors.append(FieldError(*where, "extra"))
    score.errors.sort(key=lambda e: (e.item_id, e.field, e.kind))
    return score


def expected_outcome(
    entry: dict, key: InvoiceRecord, earlier: list[InvoiceRecord]
) -> tuple[str, list[str]]:
    """
    The end state and routing signals a document should have when the
    folder's `earlier` documents (their keys) were read before it: the
    manifest's, except that LC-48 is expected only when one of them prints
    the same vendor and number.
    """
    signals = list(entry["expected_signals"])
    if DUPLICATE in signals and not check_duplicates(
        key, [peer_of(e) for e in earlier]
    ):
        signals.remove(DUPLICATE)
    end = entry["expected_end_state"]
    if not signals and entry["expected_signals"]:
        end = "checks_passed"
    return end, sorted(signals)


@dataclass
class Tally:
    hits: int = 0
    total: int = 0

    def add(self, hit: bool) -> None:
        self.hits += int(hit)
        self.total += 1

    def as_dict(self) -> dict:
        rate = self.hits / self.total if self.total else None
        return {"hits": self.hits, "total": self.total, "rate": rate}


def summarise(rows: list[dict]) -> dict:
    """
    One model's headline numbers from its documents' rows, each
    {"score": FinanceScore | None, "end": str | None, "signals": [...],
    "expected_end": str, "expected_signals": [...]}.
    """
    types, fields, routing, caught = Tally(), Tally(), Tally(), Tally()
    extra = 0
    for row in rows:
        s = row["score"]
        if s is not None:
            types.add(s.type_correct)
            fields.hits += s.fields_correct
            fields.total += s.fields_expected
            extra += s.fields_extra
        routing.add(row["end"] == row["expected_end"])
        for signal in row["expected_signals"]:
            caught.add(signal in row["signals"])
    return {
        "documents": len(rows),
        "classification": types.as_dict(),
        "fields": fields.as_dict(),
        "fields_extra": extra,
        "routing": routing.as_dict(),
        "expected_signals_raised": caught.as_dict(),
        "clean_flagged": sum(
            1
            for r in rows
            if r["expected_end"] == "checks_passed" and r["end"] != r["expected_end"]
        ),
    }
