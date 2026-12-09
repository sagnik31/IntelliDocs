"""
The checks across documents against injected faults: the re-check that
runs, without a model, when a correction, a move or a delete changes what a
document's checks depend on outside the document (pipeline/recheck.py).

Each scenario starts from dataset records as a run stores them, injects one
change (a corrected invoice number, a peer deleted, a medical document
moved into another patient's folder, a corrected printed name) and says
what the re-check must do: raise the duplicate on both invoices, clear it,
raise or not raise the patient mismatch, file the document again or leave a
person's placement alone, send a signed-off document back to review. It is
pure: no database, no model.

    python -m evals.crosscheck_faultcheck                  # report and gate
    python -m evals.crosscheck_faultcheck --write-baseline

The gate: every scenario behaves, and none that behaved in the committed
baseline (scripts/evals/crosscheck_faultcheck_baseline.json) stops.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import domains
from evals import finance_faultcheck as invoices
from evals import keys as medical
from observability.provenance import stamp
from pipeline import end_state as ends
from pipeline import recheck
from record.common import ItemStatus, Provenance

BASELINE = (
    Path(__file__).resolve().parents[2]
    / "evals"
    / "crosscheck_faultcheck_baseline.json"
)
FINANCE = domains.get("finance")
MEDICAL = domains.get("medical")
DUPLICATE, MISMATCH, UNFILED = "LC-48", "LC-13", recheck.UNFILED


# -------------------------------------------------------------------
# Records as a run stores them
# -------------------------------------------------------------------
def invoice(doc_id: str, *, number: str | None = None, vendor: str | None = None):
    """An invoice's stored record (every part checked), its number or
    vendor name optionally corrected, as JSON."""
    record = invoices.stored_record(doc_id)
    if number is not None:
        details = record.details
        text = details.printed.invoice_number.model_copy(update={"text": number})
        printed = details.printed.model_copy(update={"invoice_number": text})
        record.details = details.model_copy(update={"printed": printed})
    if vendor is not None:
        v = record.vendor
        name = v.printed.name.model_copy(update={"text": vendor})
        printed = v.printed.model_copy(update={"name": name})
        record.vendor = v.model_copy(update={"printed": printed})
    return record.model_dump(mode="json")


def flagged(data: dict, *reasons_of: str) -> dict:
    """`data` as a run stores it with the document flagged for `reasons_of`."""
    record = (
        FINANCE.stored_record(data) if "vendor" in data else MEDICAL.stored_record(data)
    )
    from pipeline.signals import SignalHit

    reasons = [SignalHit(signal=s).reason for s in reasons_of]
    record.document.provenance = record.document.provenance.model_copy(
        update={"low_confidence_reasons": reasons, "status": ItemStatus.LOW_CONFIDENCE}
    )
    return record.model_dump(mode="json")


def lab_report(doc_id: str) -> dict:
    """A medical document's answer key as a run stores it: every item checked."""
    record = medical.answer_key(doc_id)
    stamp(
        record,
        Provenance(run_id="faultcheck", node="finish", status=ItemStatus.VALIDATED),
    )
    return record.model_dump(mode="json")


def peers(*records: dict) -> list:
    return FINANCE.case_peers(list(records))


def held(data_or_record, signal: str) -> bool:
    record = data_or_record
    if isinstance(record, dict):
        pack = FINANCE if "vendor" in record else MEDICAL
        record = pack.stored_record(record)
    return signal in ends.signals_held(record)


# -------------------------------------------------------------------
# Scenarios
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Scenario:
    name: str
    fault: str
    run: Callable[[], bool]


def correction_collides() -> bool:
    """i04 and i12 are one vendor's invoices; i12's number corrected to
    i04's makes them duplicates: the re-check raises it on both."""
    a, b = invoice("i04"), invoice("i12", number="LPH/1043")
    on_b = recheck.recheck(FINANCE, b, status="checks_passed", peers=peers(a))
    on_a = recheck.recheck(FINANCE, a, status="checks_passed", peers=peers(b))
    return (
        held(on_b.record, DUPLICATE)
        and held(on_a.record, DUPLICATE)
        and on_a.status_to == on_b.status_to == ends.NEEDS_REVIEW
    )


def correction_parts() -> bool:
    """i12 and i13 print the same number; i13's corrected to another clears
    the duplicate on both."""
    a = flagged(invoice("i12"), DUPLICATE)
    b = flagged(invoice("i13", number="LPH/1102"), DUPLICATE)
    on_b = recheck.recheck(FINANCE, b, status="needs_review", peers=peers(a))
    on_a = recheck.recheck(FINANCE, a, status="needs_review", peers=peers(b))
    return (
        not held(on_b.record, DUPLICATE)
        and not held(on_a.record, DUPLICATE)
        and on_a.status_to == on_b.status_to == ends.CHECKS_PASSED
    )


def vendor_suffix_and_case() -> bool:
    """A vendor name differing only by its suffix and case, with no GSTIN on
    one side, is still one vendor: still a duplicate."""
    a = invoice("i04")
    other = invoices.answer_key("i12")
    peer = FINANCE.case_peers([invoice("i12", number="LPH/1043")])[0]
    peer = peer.model_copy(
        update={"vendor_gstin": None, "vendor_name": "LOTUS PRINT HOUSE PVT LTD"}
    )
    assert other  # the dataset still has the invoice the peer stands for
    done = recheck.recheck(FINANCE, a, status="checks_passed", peers=[peer])
    return held(done.record, DUPLICATE)


def two_gstins() -> bool:
    """The same number from two GSTINs (i05 and i09 both name Deccan Steel
    Traders) is not a duplicate."""
    a, b = invoice("i05"), invoice("i09", number="DST-2026-0091")
    done = recheck.recheck(FINANCE, b, status="checks_passed", peers=peers(a))
    return not done.changed and not held(done.record, DUPLICATE)


def peer_deleted() -> bool:
    """i12 is deleted: i13's duplicate goes, and it passes its checks."""
    b = flagged(invoice("i13"), DUPLICATE)
    done = recheck.recheck(FINANCE, b, status="needs_review", peers=peers())
    return not held(done.record, DUPLICATE) and done.status_to == ends.CHECKS_PASSED


def moved_to_another_patient() -> bool:
    """Rohan's lab report (d06) moved into Meera's folder: LC-13."""
    done = recheck.recheck(
        MEDICAL, lab_report("d06"), status="checks_passed",
        expected=medical.expected_patient("d01"),
    )  # fmt: skip
    return held(done.record, MISMATCH) and done.status_to == ends.NEEDS_REVIEW


def moved_to_own_patient() -> bool:
    """The same report moved into Rohan's own folder: no signal."""
    done = recheck.recheck(
        MEDICAL, lab_report("d06"), status="checks_passed",
        expected=medical.expected_patient("d06"),
    )  # fmt: skip
    return not done.changed and done.status_to == ends.CHECKS_PASSED


def moved_back_clears() -> bool:
    """Moved out of the wrong patient's folder into the right one: LC-13 goes."""
    data = flagged(lab_report("d06"), MISMATCH)
    done = recheck.recheck(
        MEDICAL, data, status="needs_review", expected=medical.expected_patient("d06")
    )
    return not held(done.record, MISMATCH) and done.status_to == ends.CHECKS_PASSED


def name_corrected_refiles() -> bool:
    """A filed invoice's vendor name corrected: filing is decided again, by
    the new name, as a rule's decision after the correction."""
    data = invoice("i04", vendor="Lotus Printers")
    filed = recheck.refiling(
        FINANCE, FINANCE.load_record(data), domain="finance", placed=False
    )
    key = FINANCE.filing.match_key("Lotus Printers")
    return (
        filed is not None
        and filed.outcome == "new_folder"
        and filed.key == key
        and filed.decided_by == "rule"
        and filed.evidence.after_correction is True
    )


def name_corrected_placed_stays() -> bool:
    """The same correction on an invoice a person placed: not filed again."""
    data = invoice("i04", vendor="Lotus Printers")
    filed = recheck.refiling(
        FINANCE, FINANCE.load_record(data), domain="finance", placed=True
    )
    return filed is None


def name_unreadable_unassigned() -> bool:
    """A corrected name that files nothing sends the document to
    Unassigned, which raises LC-32."""
    data = invoice("i04")
    done = recheck.recheck(
        FINANCE, data, status="checks_passed", peers=[], unfiled=True
    )
    return held(done.record, UNFILED) and done.status_to == ends.NEEDS_REVIEW


def verified_new_duplicate() -> bool:
    """A signed-off invoice that becomes a duplicate goes back to review."""
    a, b = invoice("i04"), invoice("i12", number="LPH/1043")
    done = recheck.recheck(FINANCE, b, status="verified", peers=peers(a))
    return held(done.record, DUPLICATE) and done.status_to == ends.NEEDS_REVIEW


def verified_never_by_recheck() -> bool:
    """A duplicate cleared on a document waiting in review never makes it
    verified; one a person signed off stays verified when its duplicate
    goes (nothing new was raised)."""
    b = flagged(invoice("i13"), DUPLICATE)
    cleared = recheck.recheck(FINANCE, b, status="needs_review", peers=[])
    signed = flagged(invoice("i13"), DUPLICATE)
    kept = recheck.recheck(FINANCE, signed, status="verified", peers=[])
    return (
        cleared.status_to == ends.CHECKS_PASSED
        and kept.changed
        and kept.status_to == "verified"
    )


def other_reasons_stay() -> bool:
    """A reason no context check raises (a total that doesn't add up) stays
    when the duplicate goes: only the context reasons are replaced."""
    b = flagged(invoice("i13"), DUPLICATE, "LC-42")
    done = recheck.recheck(FINANCE, b, status="needs_review", peers=[])
    return (
        not held(done.record, DUPLICATE)
        and held(done.record, "LC-42")
        and done.status_to == ends.NEEDS_REVIEW
    )


SCENARIOS = (
    Scenario("correction_collides", "duplicate", correction_collides),
    Scenario("correction_parts", "duplicate", correction_parts),
    Scenario("vendor_suffix_and_case", "duplicate", vendor_suffix_and_case),
    Scenario("two_gstins", "duplicate", two_gstins),
    Scenario("peer_deleted", "duplicate", peer_deleted),
    Scenario("moved_to_another_patient", "patient", moved_to_another_patient),
    Scenario("moved_to_own_patient", "patient", moved_to_own_patient),
    Scenario("moved_back_clears", "patient", moved_back_clears),
    Scenario("name_corrected_refiles", "filing", name_corrected_refiles),
    Scenario("name_corrected_placed_stays", "filing", name_corrected_placed_stays),
    Scenario("name_unreadable_unassigned", "filing", name_unreadable_unassigned),
    Scenario("verified_new_duplicate", "status", verified_new_duplicate),
    Scenario("verified_never_by_recheck", "status", verified_never_by_recheck),
    Scenario("other_reasons_stay", "status", other_reasons_stay),
)


# -------------------------------------------------------------------
# Running, gating, reporting
# -------------------------------------------------------------------
def run() -> dict[str, bool]:
    results = {}
    for s in SCENARIOS:
        try:
            results[s.name] = bool(s.run())
        except Exception:  # a scenario that breaks doesn't behave
            results[s.name] = False
    return results


def gate(results: dict[str, bool], baseline: dict | None) -> list[str]:
    failures = [f"{name}: did not behave" for name, ok in results.items() if not ok]
    for name, ok in ((baseline or {}).get("scenarios") or {}).items():
        if ok and name not in results:
            failures.append(f"{name}: in the baseline but no longer run")
    return failures


def report(results: dict[str, bool]) -> str:
    lines = [f"{'ok  ' if ok else 'FAIL'} {name}" for name, ok in results.items()]
    behaved = sum(results.values())
    lines.append(f"cross-document checks: {behaved}/{len(results)} scenarios behave")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.crosscheck_faultcheck")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args(argv)
    results = run()
    print(report(results))
    if args.write_baseline:
        BASELINE.write_text(
            json.dumps({"scenarios": results}, indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {BASELINE}")
    baseline = (
        json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else None
    )
    failures = gate(results, baseline)
    for f in failures:
        print("FAIL", f)
    print("cross-check fault check:", "FAIL" if failures else "ok")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
