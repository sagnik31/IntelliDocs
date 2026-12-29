"""
The end-to-end scores the recordings give today, held in CI.

    python -m evals.verify_recordings --out DIR       # replays, then checks
    python -m evals.replay_baseline DIR [--write]     # checks DIR's reports again

A replay answers every model call from a committed recording, so its scores
move only when the code, a prompt or the answer keys do. No tolerance is
needed for that: the end-to-end reports of both packs, for every model,
must give exactly the counts in scripts/evals/replay_baseline.json. A worse
count fails, and so does a better one, because a baseline left behind an
improvement would let the next change undo it unseen. `--write` writes the
reports' counts as the new baseline; commit it with the change that moved
them, and say why in the message.

Counts, not rates, so a difference reads as "1 more unsafe error". Two live
runs are compared by evals.compare instead, with tolerances, since a model's
replies vary between runs. See docs/adr/0009-measured-evals.md.
"""

import argparse
import json
import sys
from pathlib import Path

from dataset.build import DATASET_DIR

BASELINE = DATASET_DIR.parent / "replay_baseline.json"
PACKS = ("medical", "finance")

# Every count held, and whether more of it is better. A count of what there
# was to find is in neither: when it moves, the scores are of other documents.
MORE_IS_BETTER = {
    "types_right": True,
    "fields_right": True,
    "fields_extra": False,
    "derived_right": True,
    "derived_extra": False,
    "medicines_found": True,
    "values_read": True,
    "end_states_right": True,
    "signals_raised": True,
    "unsafe_errors": False,
    "unsafe_items_in_passed": False,
}


def _medical(model: dict) -> dict:
    s, routing = model["summary"], model["routing"]
    fields, derived = s["all_fields"], s["all_derived"]
    medicines = s["items"]["medications"]
    values = model["transcription"]["values"]
    return {
        "documents": s["documents"],
        "types_right": s["types"]["correct"],
        "fields_expected": fields["tp"] + fields["fn"],
        "fields_right": fields["tp"],
        "fields_extra": fields["fp"],
        "derived_expected": derived["tp"] + derived["fn"],
        "derived_right": derived["tp"],
        "derived_extra": derived["fp"],
        "medicines_expected": medicines["tp"] + medicines["fn"],
        "medicines_found": medicines["tp"],
        "values_expected": values["total"],
        "values_read": values["correct"],
        "end_states_right": routing["end_state_right"]["hits"],
        "unsafe_errors": s["unsafe"],
        "unsafe_items_in_passed": routing["unsafe_in_verified"]["hits"],
    }


def _finance(model: dict) -> dict:
    s, values = model["summary"], model["transcription"]["values"]
    return {
        "documents": s["documents"],
        "types_right": s["classification"]["hits"],
        "fields_expected": s["fields"]["total"],
        "fields_right": s["fields"]["hits"],
        "fields_extra": s["fields_extra"],
        "values_expected": values["total"],
        "values_read": values["hits"],
        "end_states_right": s["routing"]["hits"],
        "signals_expected": s["expected_signals_raised"]["total"],
        "signals_raised": s["expected_signals_raised"]["hits"],
    }


COUNTS = {"medical": _medical, "finance": _finance}


def counts_of(reports: dict[str, dict]) -> dict:
    """{pack: {model: counts}} of the packs' end-to-end reports."""
    return {
        pack: {name: COUNTS[pack](m) for name, m in sorted(report["models"].items())}
        for pack, report in reports.items()
    }


def differences(
    baseline: dict, now: dict, more_is_better: dict[str, bool] = MORE_IS_BETTER
) -> list[str]:
    """Every count that isn't the baseline's, worse ones first."""
    worse, other = [], []
    for pack in sorted({*baseline, *now}):
        a, b = baseline.get(pack, {}), now.get(pack, {})
        for model in sorted({*a, *b}):
            where = f"{pack} {model}"
            if model not in a or model not in b:
                gone = "the baseline" if model not in a else "the replay"
                worse.append(f"{where}: not in {gone}")
                continue
            for name in sorted({*a[model], *b[model]}):
                x, y = a[model].get(name), b[model].get(name)
                if x == y:
                    continue
                better = more_is_better.get(name)
                if better is None or x is None or y is None:
                    verdict = "not the same measure"
                else:
                    verdict = "better" if (y > x) is better else "WORSE"
                line = f"{where}: {name} {x} -> {y} ({verdict})"
                (other if verdict == "better" else worse).append(line)
    return worse + other


def reports_in(out: Path) -> dict[str, dict]:
    """Both packs' end-to-end reports of a verify_recordings output folder."""
    return {
        pack: json.loads(
            (out / f"{pack}-e2e" / "report.json").read_text(encoding="utf-8")
        )
        for pack in PACKS
    }


def load() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8"))


def check(out: Path) -> int:
    """0 when the replay's counts are the baseline's; else 1, and why."""
    found = differences(load(), counts_of(reports_in(out)))
    if not found:
        print("replay baseline: every count is the same")
        return 0
    for line in found:
        print(f"replay baseline: {line}", file=sys.stderr)
    print(
        f"If the change is meant: python -m evals.replay_baseline {out} --write,"
        " and commit the new baseline with it.",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("out", type=Path, help="verify_recordings' --out folder")
    parser.add_argument("--write", action="store_true", help="write the baseline")
    args = parser.parse_args(argv)
    if args.write:
        counts = counts_of(reports_in(args.out))
        BASELINE.write_text(json.dumps(counts, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE}")
        return 0
    return check(args.out)


if __name__ == "__main__":
    sys.exit(main())
