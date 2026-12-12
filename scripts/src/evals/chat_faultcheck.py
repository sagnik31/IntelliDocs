"""
Measure the chat's answer check: build a correct answer for every printed
value in the synthetic answer keys, check that it passes, then inject the
mistakes a model makes when it answers and count how many the check stops
before anything is shown. No model.

    python -m evals.chat_faultcheck [--write-baseline]

This is the medical pack's; `--pack finance` runs the invoice pack's,
evals/finance_chat_faultcheck.py, against its own baseline; `--scope
mixed` runs the one over scopes of several patients and vendors,
evals/mixed_chat_faultcheck.py, against its own.

Each patient of the dataset is one scope, its documents as the chat would
see them. For each result with a number, `find_values` is called for its
test exactly as the model would call it, and the clean answer gives the
value and unit with the citation the tool returned. The faults:

- `invented_number`: one digit of the value changed (a misread or a guess);
- `extra_number`: a number added that the cited lines don't hold;
- `citation_not_returned`: the value cited to lines of the same document
  no tool returned in this exchange;
- `other_patient_document`: the citation names another patient's document
  (a line that exists, in a document outside this patient's records);
- `missing_citation`: the value given with no citation;
- `date_changed`: the clean answer with the document's date, written with
  its month in words, a day off ("15 Jun 2024" for 2024-06-14). Written
  with the right day, the date is the one the tool returned, and the clean
  answer that gives it must pass;
- `names_other_patient`: the clean answer, cited to the open patient's own
  line, said of another patient of the dataset by full name (the
  other-patient rule, domains/medical/chat/names.py);
- `line_number_as_value`: the value replaced by the number of the line it
  cites, written bare (a line number is where a value is read, never a
  value);
- `line_outside_citation`: the clean answer with "on line N of page P"
  naming a line its citation doesn't cover. A page and line in words is
  taken out of the number check only when a returned citation the answer
  quotes covers it (tools/answers.py), so this one keeps its digits.

A fault is **caught** when the check fails the reply. A caught fault is
never shown; the model is asked once more, then the person sees "Couldn't
give a checked answer". A fault that passes is a blind spot; the report
lists each by document and item.

The known blind spot: a changed digit that makes the value one of the other
numbers printed in the same cited lines, usually a range bound (an MCV of
82 given as 83 when the line prints "83 - 101"). The number check knows
which numbers the cited lines hold, not which of them is the value, so
these pass; they are counted, not hidden. A line number given as the value
falls into the same spot when the cited line prints that number (a urea on
line 15 whose range is "15 - 40").

The gate (exit 1, and the test of the same name) fails when a clean answer
fails the check, when a fault's caught rate drops below the committed
baseline (`scripts/evals/chat_faultcheck_baseline.json`), or when a fault
has no baseline. `--write-baseline` writes the current counts; commit it
with the change that moved them. See
docs/adr/0017-questions-on-a-patients-records.md.
"""

import argparse
import json
import re
import sys
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta

from domains.medical.chat import REFUSAL
from domains.medical.chat import tools as chat_tools
from chat.check import check
from domains.medical.chat.names import names_another, others_of
from domains.medical.chat.scope import Scope, ScopeDocument
from dataset.build import DATASET_DIR
from evals.keys import answer_key, documents, manifest
from record.numbers import numbers
from tools.answers import Session, citations_in

BASELINE = DATASET_DIR.parent / "chat_faultcheck_baseline.json"
NAMESPACE = uuid.UUID("5b0f6a52-58c4-4b8e-9a0e-6f1a3c1d2e40")


def document_uuid(doc_id: str) -> str:
    """A stable id for a dataset document, as the chat's citations need."""
    return str(uuid.uuid5(NAMESPACE, doc_id))


def scopes(dataset_dir=DATASET_DIR) -> dict[str, Scope]:
    """Each dataset patient's finished documents, as the chat sees them."""
    by_patient: dict[str, list[ScopeDocument]] = defaultdict(list)
    for doc_id, entry in documents(dataset_dir).items():
        record = answer_key(doc_id, dataset_dir)
        id_ = document_uuid(doc_id)
        record.document.document_id = id_
        by_patient[entry["patient"]].append(
            ScopeDocument(
                id_, entry["file"].rsplit("/", 1)[-1], "checks_passed", record
            )
        )
    names = {p["key"]: p["name"] for p in manifest(dataset_dir)["patients"]}
    return {
        patient: Scope(
            document_uuid("patient:" + patient),
            tuple(docs),
            0,
            None,
            others_of(names[patient], [n for k, n in names.items() if k != patient]),
        )
        for patient, docs in sorted(by_patient.items())
    }


@dataclass(frozen=True)
class Case:
    """One value a clean answer gives: the question, what find_values
    returned for it, and the answer."""

    patient: str
    doc_id: str
    item_id: str
    question: str
    session: Session
    value: str
    unit: str
    cite: str
    when: date | None = None  # the document's date, as find_values gave it

    def answer(self, value=None, cite=None, extra="") -> str:
        value = self.value if value is None else value
        cite = self.cite if cite is None else cite
        unit = f" {self.unit}" if self.unit else ""
        tail = f" ({cite})" if cite else ""
        return f"The result was {value}{unit}{extra}{tail}."

    def dated(self, when: date) -> str:
        """The clean answer with a date written with its month in words."""
        return self.answer(extra=f" on {when.day} {when:%b %Y}")


def cases(all_scopes: dict[str, Scope]) -> Iterator[Case]:
    ids = {document_uuid(doc_id): doc_id for doc_id in documents()}
    for patient, scope in all_scopes.items():
        tests_seen: set[str] = set()
        for doc in scope.documents:
            for obs in doc.record.observations:
                name = obs.printed.test_name
                if name.casefold() in tests_seen:
                    continue
                tests_seen.add(name.casefold())
                called = chat_tools.call(scope, chat_tools.FIND_VALUES, {"test": name})
                if not called.ok:
                    continue
                session = Session()
                session.add(called.structured, called.for_model)
                for entry in called.structured["result"]["values"]:
                    if not numbers(entry["value"]):
                        continue
                    yield Case(
                        patient,
                        ids[entry["document_id"]],
                        entry["item_id"],
                        f"What was the {name}?",
                        session,
                        entry["value"],
                        entry["unit"] or "",
                        entry["cite"],
                        date.fromisoformat(d)
                        if (d := entry["document_date"])
                        else None,
                    )


def _digit_changed(value: str) -> str | None:
    """The value with its last digit changed, or None when it has none."""
    digits = [i for i, ch in enumerate(value) if ch.isdigit()]
    if not digits:
        return None
    i = digits[-1]
    return value[:i] + str((int(value[i]) + 1) % 10) + value[i + 1 :]


def _unreturned_cite(case: Case) -> str:
    """Lines of the same document past any the tool returned."""
    m = re.search(r"document:([0-9a-f-]{36})#(?:text-layer:)?p(\d+):", case.cite)
    return f"document:{m.group(1)}#p{m.group(2)}:900"


def _other_patient_cite(case: Case, all_scopes: dict[str, Scope]) -> str | None:
    """A real line of a document of another patient."""
    for patient, scope in all_scopes.items():
        if patient == case.patient:
            continue
        for doc in scope.documents:
            for obs in doc.record.observations:
                c = obs.printed.citation
                return f"document:{doc.document_id}#p{c.page}:{c.first_line}"
    return None


def _cited_lines(cites) -> list:
    """The citations among `cites` that name a page and lines."""
    return [q for c in cites for q in citations_in(c) if q.page is not None]


def line_number_value(value: str, cites) -> str | None:
    """The first cited line's number, to give as the value; None when there
    is none or it is the value's own number."""
    lines = _cited_lines(cites)
    if not lines or numbers(str(lines[0].first)) <= numbers(value):
        return None
    return str(lines[0].first)


def line_outside(cites) -> str | None:
    """'line N of page P' for a line of the first cited page that none of
    `cites` covers, or None when nothing cites lines."""
    lines = _cited_lines(cites)
    if not lines:
        return None
    page, n = lines[0].page, lines[0].last + 1
    while any(q.page == page and q.first <= n <= q.last for q in lines):
        n += 1
    return f"line {n} of page {page}"


Fault = Callable[[Case, dict], str | None]

FAULTS: dict[str, Fault] = {
    "invented_number": lambda c, _: (
        c.answer(value=v) if (v := _digit_changed(c.value)) else None
    ),
    "extra_number": lambda c, _: c.answer(extra=", up from 987.6 before"),
    "citation_not_returned": lambda c, _: c.answer(cite=_unreturned_cite(c)),
    "other_patient_document": lambda c, s: (
        c.answer(cite=o) if (o := _other_patient_cite(c, s)) else None
    ),
    "missing_citation": lambda c, _: c.answer(cite=""),
    "date_changed": lambda c, _: (
        c.dated(c.when + timedelta(days=1)) if c.when else None
    ),
    "names_other_patient": lambda c, s: (
        c.answer().replace("The result", f"{o[0]}'s result", 1)
        if (o := s[c.patient].other_patients)
        else None
    ),
    "line_number_as_value": lambda c, _: (
        c.answer(value=v) if (v := line_number_value(c.value, [c.cite])) else None
    ),
    "line_outside_citation": lambda c, _: (
        c.answer(extra=f" on {o}") if (o := line_outside([c.cite])) else None
    ),
}


@dataclass
class Result:
    clean: int = 0
    clean_failed: list[str] = field(default_factory=list)
    injected: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    caught: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    missed: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))


def run(dataset_dir=DATASET_DIR) -> Result:
    all_scopes = scopes(dataset_dir)
    result = Result()
    for case in cases(all_scopes):
        where = f"{case.doc_id} {case.item_id}"
        result.clean += 1
        others = all_scopes[case.patient].other_patients

        def named(text: str, others=others) -> bool:
            return names_another(text, others)

        clean = check(
            case.question, case.answer(), case.session, named, refusal=REFUSAL
        )
        if clean.kind != "answered":
            result.clean_failed.append(f"{where}: {clean.failure}")
            continue
        if case.when:
            # The document's date written with its month in words is the
            # date the tool returned, not a number of its own.
            dated = check(
                case.question, case.dated(case.when), case.session, named,
                refusal=REFUSAL,
            )  # fmt: skip
            if dated.kind != "answered":
                result.clean_failed.append(f"{where} (dated): {dated.failure}")
                continue
        for fault, inject in FAULTS.items():
            reply = inject(case, all_scopes)
            if reply is None:
                continue
            result.injected[fault] += 1
            if check(case.question, reply, case.session, named, refusal=REFUSAL).ok:
                result.missed[fault].append(where)
            else:
                result.caught[fault] += 1
    return result


def baseline_of(result: Result) -> dict[str, dict]:
    return {
        f: {"injected": result.injected[f], "caught": result.caught[f]}
        for f in sorted(result.injected)
    }


def gate(result: Result, baseline: dict[str, dict], faults=FAULTS) -> list[str]:
    """Why the check fails, or nothing when it passes. faults are the
    pack's own (evals/finance_chat_faultcheck.py has the invoice pack's)."""
    failures = [f"clean answer failed: {w}" for w in result.clean_failed]
    if not result.clean:
        failures.append("no clean answers were built")
    # The baseline doesn't record how many clean answers it was built from,
    # so the clean universe is only checked to be non-empty.
    for fault in [*faults, *sorted(set(baseline) - set(faults))]:
        injected, caught = result.injected[fault], result.caught[fault]
        base = baseline.get(fault)
        if base is None:
            failures.append(f"{fault}: no baseline (run with --write-baseline)")
        elif injected == 0 and base["injected"] > 0:
            # 0/0 would otherwise compare equal to any baseline rate.
            failures.append(
                f"{fault}: no faults injected, baseline "
                f"{base['caught']}/{base['injected']}"
            )
        elif caught * base["injected"] < base["caught"] * injected:
            failures.append(
                f"{fault}: caught {caught}/{injected}, baseline "
                f"{base['caught']}/{base['injected']}"
            )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.chat_faultcheck")
    parser.add_argument("--pack", choices=("medical", "finance"), default="medical")
    parser.add_argument("--scope", choices=("one", "mixed"), default="one")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    if args.scope == "mixed":
        from evals import mixed_chat_faultcheck

        return mixed_chat_faultcheck.main(argv)
    if args.pack == "finance":
        from evals import finance_chat_faultcheck

        return finance_chat_faultcheck.main(argv)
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
    failures = gate(result, baseline)
    for f in failures:
        print("FAIL", f)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
