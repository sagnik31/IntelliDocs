"""
The finance pack's repair eval cases: parses that need a repair, made by
injecting one fault of the pack's fault check (evals/finance_faultcheck.py)
into an answer key's parse, as evals/repair_cases.py does for the medical
pack, so both repair variants repair exactly the same parses.

    python -m evals.repair_cases --pack finance [--write]

Most of the fault check's faults are a misreading the whole document
agrees with: the value is changed on its cited line and in the text layer
too, so no re-parse could fix it. A repair case is the misreading of the
parse alone: the faulted parse on the document's own pages, as when the
model read a value wrong that the page prints right. Only faults that then
leave an *error* finding the clean document doesn't have are cases (only
errors send a parse to repair): an amount, a tax or a GSTIN misread, the
CGST and SGST halves read unequal, a line or the vendor's name dropped.
`duplicate_number` is not one: it is another invoice in the folder, not
the parse. Nor is any fault in an invoice that prints a mistake of its own
(a total that doesn't add up): its error is there after a right repair too,
so it could end repaired only by a value the page doesn't print.

Each case is named <doc>-<fault>-<n> and carries a fingerprint of its
faulted parse, so the committed list
(scripts/evals/finance/repair_cases.json) fails its test when the dataset
or the faults change. The "core" subset is one case of each fault from the
test split, spread over as many documents as the faults allow; the
dataset has no held-out split, so "extended" is the core. Case parses are
synthetic.
"""

import argparse
import json
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

from dataset.invoices import DATASET_DIR
from evals import finance_faultcheck as fc
from evals.repair_cases import (
    SUBSETS,
    VERSION,
    RepairCase,
    _errors,
    _fingerprint,
    _with_subsets,
    in_subset,
)

CASES_FILE = DATASET_DIR.parent / "repair_cases.json"
# Faults that are not the parse's: the folder holds another invoice.
NOT_REPAIRABLE = ("duplicate_number",)

__all__ = ["SUBSETS", "in_subset", "build", "case_parse", "load"]


def _walk(dataset_dir: Path) -> Iterator[tuple[RepairCase, fc.Case]]:
    for doc_id, entry in fc.documents(dataset_dir).items():
        clean_case = fc.clean_case(doc_id, dataset_dir)
        if _errors(fc.outcome(clean_case).findings):
            continue  # the page's own error: no repair removes it
        seen: dict[str, int] = {}
        for mutant in fc.mutants(clean_case):
            if mutant.fault in NOT_REPAIRABLE:
                continue
            # The parse misread; the pages print what the key holds.
            case = replace(mutant.case, pages=clean_case.pages)
            new = _errors(fc.outcome(case).findings)
            if not new:
                continue
            seen[mutant.fault] = seen.get(mutant.fault, 0) + 1
            yield (
                RepairCase(
                    id=f"{doc_id}-{mutant.fault}-{seen[mutant.fault]}",
                    doc_id=doc_id,
                    split=entry["split"],
                    fault=mutant.fault,
                    target=mutant.target,
                    errors=sorted({v for v, _, _ in new}),
                    fingerprint=_fingerprint(case),
                ),
                case,
            )


def build(dataset_dir: Path = DATASET_DIR) -> list[RepairCase]:
    """Every repair case, in document order, with its subset."""
    return _with_subsets([c for c, _ in _walk(dataset_dir)])


def case_parse(case_id: str, dataset_dir: Path = DATASET_DIR) -> fc.Case:
    """The faulted document of one case, rebuilt; checked against its fingerprint."""
    wanted = load(dataset_dir)[case_id]
    for c, case in _walk(dataset_dir):
        if c.id == case_id:
            if c.fingerprint != wanted.fingerprint:
                raise ValueError(
                    f"{case_id}: the faulted parse changed; rebuild the cases"
                )
            return case
    raise KeyError(f"{case_id}: no such case any more; rebuild the cases")


def as_json(cases: list[RepairCase]) -> str:
    data = {
        "version": VERSION,
        "about": "Finance repair eval cases: one injected fault each "
        "(python -m evals.repair_cases --pack finance)",
        "cases": [c.__dict__ for c in cases],
    }
    return json.dumps(data, indent=1) + "\n"


def load(dataset_dir: Path = DATASET_DIR) -> dict[str, RepairCase]:
    path = dataset_dir.parent / CASES_FILE.name
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != VERSION:
        raise ValueError(f"{path}: version {data.get('version')!r}")
    return {c["id"]: RepairCase(**c) for c in data["cases"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.repair_cases --pack finance")
    parser.add_argument("--write", action="store_true", help=f"write {CASES_FILE.name}")
    args = parser.parse_args(argv)
    cases = build()
    by: dict[str, list[int]] = {}
    for c in cases:
        by.setdefault(c.fault, [0, 0])
        by[c.fault][0] += 1
        by[c.fault][1] += c.subset is not None
    for fault, (n, chosen) in sorted(by.items()):
        print(f"{fault:20} {n:4} cases, {chosen} in core")
    print(f"{len(cases)} cases; core {sum(c.subset == 'core' for c in cases)}")
    if args.write:
        CASES_FILE.write_text(as_json(cases), encoding="utf-8")
        print(f"wrote {CASES_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
