"""
The finance pack's overview fault check: the folder summary's overview
check (domains/finance/summary/overview.py) against injected mistakes,
with no model.

    python -m evals.overview_faultcheck --pack finance [--write-baseline]

For each set of facts (each synthetic folder, and each folder with one of
its invoices left out, so the facts vary), code writes overviews that say
only what the facts say; each must pass. Then one mistake at a time is put
into a correct overview, and the check must reject it:

- amount_digit: an amount with a digit changed;
- invented_amount: an amount the facts don't hold, said of a vendor;
- swapped_amount: one vendor's total said of another, in its own sentence;
- swapped_in_list: two vendors' totals swapped inside one sentence that
  names both (the hardest: each amount still has a vendor's name near it);
- month_swapped: one month's total said of another month;
- wrong_count: a vendor's count of invoices changed;
- invented_vendor: a vendor the facts don't name;
- invented_tax: a tax head the facts don't hold (TDS);
- wrong_date: a date of the range changed;
- wrong_largest: "largest" said of a vendor that hasn't the largest total;
- judgement: a judgement of the spending;
- advice: advice on what to do.

The gate is the committed baseline
(scripts/evals/finance/overview_faultcheck_baseline.json): every correct
overview must pass, and no fault's catch rate may fall below it. The
baseline only goes up. The medical overview check is measured by its tests
and the overview eval. See docs/finance.md.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field

from dataset.invoices import DATASET_DIR
from domains.finance.summary.facts import Facts, Group, build_facts, money
from domains.finance.summary.overview import check, facts_text
from evals.chat_faultcheck import Result, _digit_changed, baseline_of, gate
from evals.finance_overview import folder_inputs, folders

BASELINE = DATASET_DIR.parent / "overview_faultcheck_baseline.json"


def _n(count: int) -> str:
    return "invoice" if count == 1 else "invoices"


@dataclass
class Unit:
    name: str
    facts: Facts
    clean: list[str] = field(default_factory=list)


def units(dataset_dir=DATASET_DIR) -> list[Unit]:
    out = []
    for folder in folders(dataset_dir):
        rows = folder_inputs(folder, dataset_dir)
        sets = [(folder, rows)] + [
            (f"{folder}-{r.document_id}", [x for x in rows if x is not r]) for r in rows
        ]
        for name, inputs in sets:
            facts = build_facts(inputs)
            if facts.total.amounts:
                out.append(Unit(name, facts, clean_overviews(facts)))
    return out


def _vendor(g: Group) -> str:
    return f"{g.label} totals {money(g.total)} across {g.count} {_n(g.count)}."


def clean_overviews(f: Facts) -> list[str]:
    """Overviews that say only what the facts say, written by code."""
    n = len(f.invoices)
    head = (
        f"The folder holds {n} {_n(n)} dated {f.first.isoformat()} to"
        f" {f.last.isoformat()}, totalling Rs. {money(f.total.total)}."
        if f.first
        else f"The folder holds {n} {_n(n)}, totalling Rs. {money(f.total.total)}."
    )
    top = f.by_vendor[0]
    largest = (
        f" {top.label} has the largest total, {money(top.total)}."
        if len(f.by_vendor) == 1 or f.by_vendor[1].total < top.total
        else ""
    )
    vendors = " ".join(_vendor(g) for g in f.by_vendor[:2])
    months = " ".join(
        f"In {g.label}, invoices totalled {money(g.total)}." for g in f.by_month[:2]
    )
    taxes = " ".join(f"{g.label} totals {money(g.total)}." for g in f.by_tax)
    review = f" {f.awaiting} {_n(f.awaiting)} await review."
    return [
        head + largest + review,
        vendors,
        " ".join(x for x in (months, taxes) if x),
    ]


def _with_digit_changed(text: str, value: str) -> str | None:
    changed = _digit_changed(value)
    return text.replace(value, changed, 1) if changed and value in text else None


def faults(u: Unit) -> dict[str, str | None]:
    """Each fault's overview for the unit, or None where it can't be made."""
    f = u.facts
    first, *rest = f.by_vendor
    second = rest[0] if rest else None
    m1, m2 = (f.by_month + [None, None])[:2]
    head = u.clean[0]
    distinct = second is not None and second.total != first.total
    return {
        "amount_digit": _with_digit_changed(head, money(f.total.total)),
        "invented_amount": f"{first.label} also charged 4321.09.",
        "swapped_amount": (
            f"{second.label} totals {money(first.total)}." if distinct else None
        ),
        "swapped_in_list": (
            f"{first.label} totals {money(second.total)} and {second.label}"
            f" totals {money(first.total)}."
            if distinct
            else None
        ),
        "month_swapped": (
            f"In {m2.label}, invoices totalled {money(m1.total)}."
            if m2 is not None and m1.total != m2.total
            else None
        ),
        "wrong_count": (f"{first.label} sent {first.count + 7} invoices."),
        "invented_vendor": f"Acme Widgets totals {money(first.total)}.",
        "invented_tax": "TDS totals 500.00.",
        "wrong_date": (
            _with_digit_changed(head, f.first.isoformat()) if f.first else None
        ),
        "wrong_largest": (
            f"{second.label} has the largest total."
            if distinct and second.total < first.total
            else None
        ),
        "judgement": head + " The spending is excessive.",
        "advice": head + " You should dispute the largest invoice.",
    }


FAULTS = (
    "amount_digit",
    "invented_amount",
    "swapped_amount",
    "swapped_in_list",
    "month_swapped",
    "wrong_count",
    "invented_vendor",
    "invented_tax",
    "wrong_date",
    "wrong_largest",
    "judgement",
    "advice",
)


def run(dataset_dir=DATASET_DIR) -> Result:
    result = Result()
    for u in units(dataset_dir):
        lines = facts_text(u.facts)
        for i, text in enumerate(u.clean):
            result.clean += 1
            r = check(text, lines)
            if not r.ok:
                result.clean_failed.append(f"{u.name} #{i}: {r}")
        for fault, text in faults(u).items():
            if text is None:
                continue
            result.injected[fault] += 1
            if check(text, lines).ok:
                result.missed[fault].append(u.name)
            else:
                result.caught[fault] += 1
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.overview_faultcheck")
    parser.add_argument("--pack", required=True)
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    if args.pack != "finance":
        print(
            f"no overview fault check for the {args.pack!r} pack: the patient"
            " overview's check is measured by its tests and evals.overview",
            file=sys.stderr,
        )
        return 2
    result = run()
    print(f"clean overviews: {result.clean}, failed: {len(result.clean_failed)}")
    for w in result.clean_failed[:5]:
        print("  clean failed:", w)
    for fault in FAULTS:
        missed = result.missed[fault]
        print(
            f"  {fault}: caught {result.caught[fault]}/{result.injected[fault]}"
            + (f"; missed: {', '.join(missed[:5])}" if missed else "")
        )
    if args.write_baseline:
        BASELINE.write_text(
            json.dumps(baseline_of(result), indent=2) + "\n", encoding="utf-8"
        )
        print(f"baseline written to {BASELINE}")
        return 0
    baseline = (
        json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    )
    failures = gate(result, baseline, FAULTS)
    for f in failures:
        print("FAIL", f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
