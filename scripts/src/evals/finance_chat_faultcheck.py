"""
The invoice pack's chat fault check: the same measure as
evals/chat_faultcheck.py, on the synthetic invoices
(scripts/evals/finance/dataset/). Build a correct answer for every amount
the folder's tools return, check that it passes, then inject the mistakes
a model makes when it answers and count how many the answer check stops
before anything is shown. No model.

    python -m evals.chat_faultcheck --pack finance [--write-baseline]

Each folder of the dataset is one scope, its invoices as the chat would
see them. For each amount (total, subtotal, CGST, SGST, IGST, cess),
`find_invoice_values` is called as the model would call it, and the clean
answers give each invoice's amount with the line the tool returned, and
the sum code worked out, cited to every line it was worked out from. The
faults:

- `invented_number`: one digit of the amount or the sum changed;
- `extra_number`: a number added that the cited lines don't hold;
- `citation_not_returned`: the amount cited to lines of the same invoice
  no tool returned in this exchange;
- `other_folder_document`: the amount cited to a real line of an invoice
  in another folder;
- `missing_citation`: the amount given with no citation;
- `sum_cited_to_one_line`: the sum cited to the first line it was worked
  out from only, as if one invoice held it;
- `wrong_group`: a group's sum from `spend_over_time` (by month or by
  vendor) cited to another group's lines, as if it were that month's or
  vendor's;
- `line_number_as_value` and `line_outside_citation`: as in
  evals/chat_faultcheck.py, the number of a cited line given as the amount,
  and a line no citation of the answer covers named in words.

The clean answers also give each `spend_over_time` group of two or more
invoices (the total by month and by vendor), cited to every line it adds,
and the faults above that fit a sum are put into them too.

A fault is caught, missed and gated as in evals/chat_faultcheck.py,
against this pack's own baseline
(`scripts/evals/finance/chat_faultcheck_baseline.json`). There is no
other-patient fault: a folder has no person's name to confuse. See
docs/adr/0018-domain-packs.md.
"""

import argparse
import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

from chat.check import check
from dataset.invoices import DATASET_DIR
from domains.finance import chat as invoice_chat
from domains.finance.chat import REFUSAL, InvoiceScope, scope_of
from record.numbers import numbers
from evals.chat_faultcheck import (
    Result,
    _digit_changed,
    baseline_of,
    gate,
    line_number_value,
    line_outside,
)
from evals.finance_faultcheck import answer_key, documents, manifest
from tools.answers import Session

BASELINE = DATASET_DIR.parent / "chat_faultcheck_baseline.json"
NAMESPACE = uuid.UUID("0d7c2f4e-3b1a-4f60-9c55-2a8e6b4d9f11")
AMOUNTS = ("total", "subtotal", "cgst", "sgst", "igst", "cess")


def document_uuid(doc_id: str) -> str:
    """A stable id for a dataset invoice, as the chat's citations need."""
    return str(uuid.uuid5(NAMESPACE, doc_id))


def scopes(dataset_dir=DATASET_DIR) -> dict[str, InvoiceScope]:
    """Each dataset folder's invoices, as the chat sees them."""
    rows: dict[str, list] = {f["key"]: [] for f in manifest(dataset_dir)["folders"]}
    for doc_id, entry in documents(dataset_dir).items():
        id_ = document_uuid(doc_id)
        record = answer_key(doc_id, dataset_dir).model_dump(mode="json")
        record["document"]["document_id"] = id_
        name = entry["file"].rsplit("/", 1)[-1]
        rows[entry["folder"]].append((id_, name, "checks_passed", record, None))
    return {
        folder: scope_of(folder_rows, document_uuid("folder:" + folder), None)
        for folder, folder_rows in sorted(rows.items())
    }


@dataclass(frozen=True)
class Case:
    """One answer: an invoice's amount, or a sum, with the lines it cites."""

    folder: str
    where: str
    question: str
    session: Session
    value: str
    cites: tuple[str, ...]
    is_sum: bool
    # A spend_over_time group's: another group's lines, for wrong_group.
    other_group: tuple[str, ...] = ()

    def answer(self, value=None, cites=None, extra="") -> str:
        value = self.value if value is None else value
        cites = self.cites if cites is None else cites
        tail = "".join(f" ({c})" for c in cites)
        return f"The amount was {value}{extra}{tail}."


def cases(all_scopes: dict[str, InvoiceScope]) -> Iterator[Case]:
    ids = {document_uuid(doc_id): doc_id for doc_id in documents()}
    for folder, scope in all_scopes.items():
        for amount in AMOUNTS:
            called = invoice_chat.call(
                scope, invoice_chat.FIND_INVOICE_VALUES, {"amount": amount}
            )
            if not called.ok:
                continue
            session = Session()
            session.add(called.structured, called.for_model)
            result = called.structured["result"]
            question = f"What was the {amount}?"
            for entry in result["values"]:
                if numbers(entry["amount"]):
                    yield Case(
                        folder,
                        f"{ids[entry['document_id']]} {amount}",
                        question,
                        session,
                        entry["amount"],
                        (entry["cite"],),
                        False,
                    )
            total = result.get("sum")
            if total and total["count"] > 1:
                yield Case(
                    folder,
                    f"{folder} sum of {amount}",
                    f"What do the {amount} amounts add up to?",
                    session,
                    total["sum"],
                    tuple(total["cite"].split()),
                    True,
                )
        for group_by in ("month", "vendor"):
            yield from _group_cases(folder, scope, group_by)


def _group_cases(folder: str, scope: InvoiceScope, group_by: str) -> Iterator[Case]:
    """Each spend_over_time group of two or more invoices, as an answer."""
    called = invoice_chat.call(
        scope, invoice_chat.SPEND_OVER_TIME, {"group_by": group_by}
    )
    if not called.ok:
        return
    session = Session()
    session.add(called.structured, called.for_model)
    groups = called.structured["result"]["groups"]
    for i, g in enumerate(groups):
        if g["count"] < 2:
            continue
        others = [o for o in groups[i + 1 :] + groups[:i] if o["sum"] != g["sum"]]
        name = g.get("month") or g.get("vendor")
        yield Case(
            folder,
            f"{folder} {group_by} {name}",
            f"How much was spent by {group_by}?",
            session,
            g["sum"],
            tuple(g["cite"].split()),
            True,
            tuple(others[0]["cite"].split()) if others else (),
        )


def _unreturned_cite(case: Case) -> str:
    """Lines of the same invoice past any the tool returned."""
    m = re.search(r"document:([0-9a-f-]{36})#p(\d+):", case.cites[0])
    return f"document:{m.group(1)}#p{m.group(2)}:900"


def _other_folder_cite(case: Case, all_scopes: dict[str, InvoiceScope]) -> str | None:
    """A real total line of an invoice in another folder."""
    for folder, scope in all_scopes.items():
        if folder == case.folder:
            continue
        for doc in scope.documents:
            entry = invoice_chat._amount_entry(doc, "total")
            if entry:
                return entry["cite"]
    return None


FAULTS = {
    "invented_number": lambda c, _: (
        c.answer(value=v) if (v := _digit_changed(c.value)) else None
    ),
    "extra_number": lambda c, _: c.answer(extra=", up from 987.6 before"),
    "citation_not_returned": lambda c, _: (
        None if c.is_sum else c.answer(cites=(_unreturned_cite(c),))
    ),
    "other_folder_document": lambda c, s: (
        None
        if c.is_sum
        else (c.answer(cites=(o,)) if (o := _other_folder_cite(c, s)) else None)
    ),
    "missing_citation": lambda c, _: c.answer(cites=()),
    "sum_cited_to_one_line": lambda c, _: (
        c.answer(cites=c.cites[:1]) if c.is_sum else None
    ),
    "wrong_group": lambda c, _: (
        c.answer(cites=c.other_group) if c.other_group else None
    ),
    "line_number_as_value": lambda c, _: (
        c.answer(value=v) if (v := line_number_value(c.value, c.cites)) else None
    ),
    "line_outside_citation": lambda c, _: (
        c.answer(extra=f" on {o}") if (o := line_outside(c.cites)) else None
    ),
}


def run(dataset_dir=DATASET_DIR) -> Result:
    all_scopes = scopes(dataset_dir)
    result = Result()
    for case in cases(all_scopes):
        result.clean += 1
        clean = check(case.question, case.answer(), case.session, refusal=REFUSAL)
        if clean.kind != "answered":
            result.clean_failed.append(f"{case.where}: {clean.failure}")
            continue
        for fault, inject in FAULTS.items():
            reply = inject(case, all_scopes)
            if reply is None:
                continue
            result.injected[fault] += 1
            if check(case.question, reply, case.session, refusal=REFUSAL).ok:
                result.missed[fault].append(case.where)
            else:
                result.caught[fault] += 1
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.chat_faultcheck --pack finance"
    )
    parser.add_argument("--pack", default="finance")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    result = run()
    print(f"clean answers: {result.clean}, failed: {len(result.clean_failed)}")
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
