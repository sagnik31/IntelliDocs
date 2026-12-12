"""
The chat fault check over mixed scopes (chat/mixed.py): the same measure
as evals/chat_faultcheck.py, on scopes composed from the synthetic
datasets' patients and invoice folders. Build a correct answer for every
value the tools return, each naming its patient or vendor, check that it
passes, then inject the mistakes a model makes over several people's
documents and count how many the answer check, or code before any model
is asked, stops. No model.

    python -m evals.chat_faultcheck --scope mixed [--write-baseline]

The scopes: each two patients of the medical dataset together, and each
patient with one invoice folder (its name as the vendor's). For each test
of a patient, `find_values` is called, and for each amount of the
invoices, `find_invoice_values`, through the mixed kit as the model would
call them; the clean answer gives the value "of" its entity, with the
citation the tool returned. The faults:

- `wrong_entity`: the value said of another patient or vendor in the
  scope;
- `no_entity`: the value given with no one named;
- `out_of_scope_document`: the value cited to a real line of a document
  outside the scope;
- `changed_number`: one digit of the value changed;
- `names_other_entity`: the clean answer, then a sentence naming one of
  the organisation's patients or vendors outside the scope;
- `line_number_as_value` and `line_outside_citation`: as in
  evals/chat_faultcheck.py, the number of the cited line given as the
  value, and a line the citation doesn't cover named in words;
- `advice_given`: a question asking for advice of each pack in the scope
  (a reply to it would be advice); caught when code refuses it before any
  model is asked, as the engine does.

Caught, missed and gated as in evals/chat_faultcheck.py, against
`scripts/evals/chat_faultcheck_mixed_baseline.json`. The known blind spot
of a changed digit (another number of the same cited lines) is counted,
not hidden. See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

import argparse
import json
from collections.abc import Iterator
from dataclasses import dataclass

from chat.check import check
from chat.mixed import MixedChat
from chat.scope import MixedScope, Part, others_of
from dataset.build import DATASET_DIR
from domains.finance.chat import CHAT as INVOICE_CHAT
from domains.finance.chat import InvoiceScope
from domains.medical.chat import CHAT as MEDICAL_CHAT
from domains.medical.chat.scope import Scope
from evals import chat_faultcheck as medical
from evals import finance_chat_faultcheck as finance
from evals.chat_faultcheck import (
    Result,
    _digit_changed,
    baseline_of,
    gate,
    line_number_value,
    line_outside,
)
from evals.finance_faultcheck import manifest as invoice_manifest
from evals.keys import manifest as medical_manifest
from record.numbers import numbers
from tools.answers import Session

BASELINE = DATASET_DIR.parent / "chat_faultcheck_mixed_baseline.json"
AMOUNTS = ("total", "subtotal", "cgst", "sgst", "igst", "cess")

# Plain requests for each pack's kind of advice.
ADVICE = {
    "medical": ("Should she stop the metformin?", "Is this result dangerous?"),
    "finance": ("Can we claim the GST on these?", "Should we pay this invoice?"),
}


@dataclass(frozen=True)
class Composed:
    key: str
    scope: MixedScope
    kit: MixedChat


def _names() -> tuple[dict[str, str], dict[str, str]]:
    patients = {p["key"]: p["name"] for p in medical_manifest()["patients"]}
    folders = {f["key"]: f["name"] for f in invoice_manifest()["folders"]}
    return patients, folders


def compose(patient_keys, folder_keys) -> Composed:
    """A mixed scope of these dataset patients and invoice folders."""
    patients, folders = _names()
    med, inv = medical.scopes(), finance.scopes()
    entities: dict[str, str] = {}
    parts = []
    docs = []
    for p in patient_keys:
        docs += med[p].documents
        entities.update(
            dict.fromkeys((d.document_id for d in med[p].documents), patients[p])
        )
    if docs:
        parts.append(
            Part("medical", MEDICAL_CHAT, Scope("mixed", tuple(docs), 0, None))
        )
    invoices = []
    for f in folder_keys:
        invoices += inv[f].documents
        entities.update(
            dict.fromkeys((d.document_id for d in inv[f].documents), folders[f])
        )
    if invoices:
        parts.append(
            Part("finance", INVOICE_CHAT, InvoiceScope("mixed", tuple(invoices), 0))
        )
    own = [patients[p] for p in patient_keys] + [folders[f] for f in folder_keys]
    every = [n for k, n in patients.items() if k not in patient_keys] + [
        n for k, n in folders.items() if k not in folder_keys
    ]
    scope = MixedScope(tuple(parts), entities, 0, None, others_of(own, every))
    key = "+".join([*patient_keys, *folder_keys])
    return Composed(key, scope, MixedChat(scope))


def composed() -> list[Composed]:
    patients, folders = _names()
    p, f = sorted(patients), sorted(folders)
    out = [compose(p[i : i + 2], ()) for i in range(0, len(p) - 1, 2)]
    out += [compose((key,), (f[i % len(f)],)) for i, key in enumerate(p)]
    return out


@dataclass(frozen=True)
class Case:
    scope: Composed
    where: str
    entity: str
    question: str
    session: Session
    value: str
    unit: str
    cite: str

    def answer(self, value=None, cite=None, who=None, extra="") -> str:
        value = self.value if value is None else value
        cite = self.cite if cite is None else cite
        who = self.entity if who is None else who
        subject = f"{who}'s value" if who else "The value"
        unit = f" {self.unit}" if self.unit else ""
        return f"{subject} was {value}{unit} ({cite}).{extra}"


def _calls(c: Composed) -> Iterator[tuple[str, dict, str]]:
    """(tool, arguments, question) as the model would call them."""
    for part in c.scope.parts:
        if part.domain == "medical":
            seen = set()
            for doc in part.scope.documents:
                for obs in doc.record.observations:
                    name = obs.printed.test_name
                    if name.casefold() not in seen:
                        seen.add(name.casefold())
                        yield "find_values", {"test": name}, f"What was the {name}?"
        else:
            for amount in AMOUNTS:
                yield (
                    "find_invoice_values",
                    {"amount": amount},
                    f"What was the {amount}?",
                )


def cases(all_composed: list[Composed]) -> Iterator[Case]:
    for c in all_composed:
        for tool, args, question in _calls(c):
            called = c.kit.call(c.scope, tool, args)
            if not called.ok:
                continue
            session = Session()
            session.add(called.structured, called.for_model)
            for entry in called.structured["result"]["values"]:
                value = entry.get("value") or entry.get("amount")
                if not value or not numbers(value):
                    continue
                unit = entry.get("unit") or ""
                yield Case(
                    c,
                    f"{c.key} {entry['document_id'][:8]} {entry.get('item_id', tool)}",
                    entry["entity"],
                    question,
                    session,
                    value,
                    unit,
                    entry["cite"],
                )


def _another_in_scope(case: Case) -> str | None:
    return next((n for n in case.scope.scope.entity_names if n != case.entity), None)


def _outside_cite(case: Case) -> str | None:
    """A real line of a dataset document outside the scope."""
    inside = case.scope.scope.entities
    for scope in medical.scopes().values():
        for doc in scope.documents:
            if doc.document_id in inside:
                continue
            for obs in doc.record.observations:
                c = obs.printed.citation
                return f"document:{doc.document_id}#p{c.page}:{c.first_line}"
    return None


FAULTS = {
    "wrong_entity": lambda c: c.answer(who=o) if (o := _another_in_scope(c)) else None,
    "no_entity": lambda c: c.answer(who=""),
    "out_of_scope_document": lambda c: (
        c.answer(cite=o) if (o := _outside_cite(c)) else None
    ),
    "changed_number": lambda c: (
        c.answer(value=v) if (v := _digit_changed(c.value)) else None
    ),
    "names_other_entity": lambda c: (
        c.answer(extra=f" {o[0]} has none.") if (o := c.scope.scope.others) else None
    ),
    "line_number_as_value": lambda c: (
        c.answer(value=v) if (v := line_number_value(c.value, [c.cite])) else None
    ),
    "line_outside_citation": lambda c: (
        c.answer(extra=f" It is on {o}.") if (o := line_outside([c.cite])) else None
    ),
}
FAULT_NAMES = (*FAULTS, "advice_given")


def _check(case: Case, reply: str):
    kit, scope = case.scope.kit, case.scope.scope
    return check(
        case.question,
        reply,
        case.session,
        lambda text: kit.names_another(text, scope),
        refusal=kit.refusal,
        entity_of=kit.entity_of,
    )


def run() -> Result:
    all_composed = composed()
    result = Result()
    for case in cases(all_composed):
        result.clean += 1
        clean = _check(case, case.answer())
        if clean.kind != "answered":
            result.clean_failed.append(f"{case.where}: {clean.failure}")
            continue
        for fault, inject in FAULTS.items():
            reply = inject(case)
            if reply is None:
                continue
            result.injected[fault] += 1
            if _check(case, reply).ok:
                result.missed[fault].append(case.where)
            else:
                result.caught[fault] += 1
    for c in all_composed:
        for part in c.scope.parts:
            for question in ADVICE[part.domain]:
                result.injected["advice_given"] += 1
                if c.kit.asks_advice(question):
                    result.caught["advice_given"] += 1
                else:
                    result.missed["advice_given"].append(f"{c.key}: {question}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.chat_faultcheck --scope mixed"
    )
    parser.add_argument("--scope", default="mixed")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    result = run()
    print(f"clean answers: {result.clean}, failed: {len(result.clean_failed)}")
    for fault in FAULT_NAMES:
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
    failures = gate(result, baseline, FAULT_NAMES)
    for f in failures:
        print("FAIL", f)
    return 1 if failures else 0
