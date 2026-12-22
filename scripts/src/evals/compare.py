"""
Compare two eval runs and gate the second on the first.

    python -m evals.compare A B [--known-stale] [--subset]

A and B are history entries (scripts/evals/history/*.json) or report.json
files. For each model in A, B must have it too, and each metric may move
the wrong way by at most its tolerance. Unsafe errors may never rise,
whether over all clinical items or inside the auto-verified documents.
Prints a table of every metric and exits 1 when any check fails.

Only like runs are compared: the same dataset, the same models, and each
model on the same documents (so the same split). Otherwise the command
says what differs and exits 2 without a table, since a change in the
documents moves every number for a reason that is not the change tested.
With --known-stale the documents on the list of stale recordings
(evals/stale.py) are taken out of A first, its numbers worked out again from
its full report; B must then have run exactly the rest. With --subset, B
(a report.json) may have run more models and documents than A, and only A's
are compared, B's numbers worked out again over them, so a run of every
document can be set beside a tier that measured fewer
(docs/adr/0009-measured-evals.md).

The tolerances are for live runs, where the same request can get another
reply. One point of field F1 is about 15 of the dataset's 1500 fields. A
replay's replies are fixed, so CI holds it to exact counts instead
(evals/replay_baseline.py).
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from evals import stale
from evals.history import REPORTS_DIR, read, restricted, stage_of

# Metric -> how far it may fall (a rate, 0.01 = one point). Higher is better.
MAY_FALL = {
    "field_f1": 0.01,
    "derived_f1": 0.01,
    "medicine_recall": 0.0,
    "value_recall": 0.01,
    "end_state_right": 0.0,
}
# Counts that may never rise.
NEVER_RISE = ("unsafe", "unsafe_in_verified")


@dataclass(frozen=True)
class Check:
    model: str
    metric: str
    before: float | int | None
    after: float | int | None
    ok: bool
    rule: str

    @property
    def change(self) -> str:
        if self.before is None or self.after is None:
            return "-"
        d = self.after - self.before
        return f"{d:+.1%}" if isinstance(d, float) else f"{d:+d}"


def _rate(c: dict | None) -> float | None:
    return c["hits"] / c["total"] if c and c["total"] else None


def _values(m: dict) -> dict:
    r = m.get("routing") or {}
    return {
        "field_f1": m["field_f1"],
        "derived_f1": m["derived_f1"],
        "medicine_recall": m["medicine_recall"],
        "value_recall": m["value_recall"],
        "end_state_right": _rate(r.get("end_state_right")),
        "unsafe": m["unsafe"],
        "unsafe_in_verified": (r.get("unsafe_in_verified") or {}).get("hits"),
    }


def unlike(a: dict, b: dict) -> list[str]:
    """Why runs `a` and `b` can't be compared; empty when they can."""
    why = []
    if stage_of(a) != stage_of(b):
        why.append(f"stage {stage_of(a)} vs {stage_of(b)}")
    if a.get("dataset") != b.get("dataset"):
        why.append(f"dataset {a.get('dataset')!r} vs {b.get('dataset')!r}")
    if set(a["models"]) != set(b["models"]):
        why.append(f"models {sorted(a['models'])} vs {sorted(b['models'])}")
    docs_a, docs_b = a.get("documents"), b.get("documents")
    if docs_a is None or docs_b is None:
        why.append("one run does not list its documents")
    else:
        for model in sorted(set(a["models"]) & set(b["models"])):
            x, y = docs_a.get(model), docs_b.get(model)
            if x != y:
                only_a = sorted(set(x or ()) - set(y or ()))
                only_b = sorted(set(y or ()) - set(x or ()))
                why.append(
                    f"{model}: documents differ (only in A: {only_a or '-'}; "
                    f"only in B: {only_b or '-'})"
                )
    return why


def within(a: dict, b: dict, report: dict) -> dict:
    """B narrowed to A's models and documents, its numbers worked out again
    from its full report. What A ran and B didn't is still missing, so
    `unlike` still refuses it."""
    if "models" not in report or "report_version" not in report:
        raise SystemExit("--subset needs B to be a report.json")
    models, docs = {}, {}
    for model, ids in a["documents"].items():
        if model not in report["models"]:
            continue
        docs[model] = sorted(set(b["documents"].get(model) or ()) & set(ids))
        models[model] = restricted(report["models"][model], docs[model])
    return {**b, "models": models, "documents": docs}


def compare(a: dict, b: dict) -> list[Check]:
    checks = []
    for model, before_m in a["models"].items():
        after_m = b["models"].get(model)
        if after_m is None:
            checks.append(Check(model, "model", None, None, False, "missing in B"))
            continue
        before, after = _values(before_m), _values(after_m)
        for metric, fall in MAY_FALL.items():
            x, y = before[metric], after[metric]
            ok = x is None or (y is not None and y >= x - fall - 1e-12)
            rule = f"may fall {fall:.0%}" if fall else "may not fall"
            checks.append(Check(model, metric, x, y, ok, rule))
        for metric in NEVER_RISE:
            x, y = before[metric], after[metric]
            ok = x is None or (y is not None and y <= x)
            checks.append(Check(model, metric, x, y, ok, "may not rise"))
    return checks


def _show(v) -> str:
    if v is None:
        return "-"
    return f"{v:.1%}" if isinstance(v, float) else str(v)


def render(a: dict, b: dict, checks: list[Check]) -> str:
    lines = [
        f"A: {a['label']} ({a['generated_at']})",
        f"B: {b['label']} ({b['generated_at']})",
        "",
        "| Model | Metric | A | B | Change | Rule | |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for c in checks:
        lines.append(
            f"| `{c.model}` | {c.metric} | {_show(c.before)} | {_show(c.after)} | "
            f"{c.change} | {c.rule} | {'ok' if c.ok else '**FAIL**'} |"
        )
    failed = [c for c in checks if not c.ok]
    lines += ["", "PASS" if not failed else f"FAIL: {len(failed)} check(s)"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    known_stale, subset = "--known-stale" in argv, "--subset" in argv
    argv = [a for a in argv if a not in ("--known-stale", "--subset")]
    if len(argv) != 2:
        print(
            "usage: python -m evals.compare A B [--known-stale] [--subset]",
            file=sys.stderr,
        )
        return 2
    a, b = read(Path(argv[0])), read(Path(argv[1]))
    if known_stale:
        listed = stale.load("e2e")
        path = REPORTS_DIR.parent / a["report"] / "report.json"
        report = json.loads(path.read_text(encoding="utf-8"))
        a["documents"] = {
            m: stale.without(ids, listed, m) for m, ids in a["documents"].items()
        }
        a["models"] = {
            m: restricted(report["models"][m], a["documents"][m]) for m in a["models"]
        }
        print(stale.notice("e2e", listed))
    if subset:
        b = within(a, b, json.loads(Path(argv[1]).read_text(encoding="utf-8")))
    why = unlike(a, b)
    if why:
        print("not comparable: " + "; ".join(why), file=sys.stderr)
        return 2
    checks = compare(a, b)
    sys.stdout.write(render(a, b, checks))
    return 0 if all(c.ok for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
