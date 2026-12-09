"""
The check that every recorded medical document is routed by the packs'
rules, run on the replayed eval reports in CI.

    python -m evals.routing_replay_check <report.json or its folder>...

Each report is a replayed document eval's (`evals.run`) or prompt-injection
eval's (`evals.injection`). Every unit of every model in it must have been
routed by `rule` to the medical domain: none by the embedding model, none
left to a person, none by a domain the eval named (the evals leave the
domain to the route step). A replay holds no embedding reply, so a unit
that needed one would already have failed its replay; this check catches
the rest, and a report with no unit at all. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.

Exit 0 when every unit passes, 1 with the units that don't (document ids,
models and routes only), 2 for a report that can't be read.
"""

import argparse
import json
import sys
from pathlib import Path

DOMAIN = "medical"
DECIDED_BY = "rule"


def units(report: dict) -> list[tuple[str, str, dict | None]]:
    """(model, document id, route) for every unit of a run or injection report."""
    found = []
    for model, data in (report.get("models") or {}).items():
        routing = data.get("routing")
        if routing is not None:  # the document eval's
            rows = [(r["document"], r.get("route")) for r in routing["documents"]]
        else:  # the injection eval's
            rows = [(r["id"], r.get("route")) for r in data.get("documents") or []]
        found += [(model, doc, route) for doc, route in rows]
    return found


def problems(report: dict, *, domain: str = DOMAIN) -> list[str]:
    """Why the report fails the check; empty when every unit was routed by rule."""
    found = units(report)
    if not found:
        return ["no unit in the report"]
    wrong = []
    for model, doc, route in found:
        if route is None:
            wrong.append(f"{model} {doc}: no route")
        elif (route.get("domain"), route.get("decided_by")) != (domain, DECIDED_BY):
            wrong.append(
                f"{model} {doc}: {route.get('domain')} by {route.get('decided_by')}"
            )
    return wrong


def _path(arg: str) -> Path:
    path = Path(arg)
    return path / "report.json" if path.is_dir() else path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("reports", nargs="+", help="report.json files or folders")
    parser.add_argument("--domain", default=DOMAIN)
    args = parser.parse_args(argv)
    failed = False
    for arg in args.reports:
        path = _path(arg)
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"FAIL {path}: can't read the report ({type(e).__name__})")
            return 2
        wrong = problems(report, domain=args.domain)
        if wrong:
            failed = True
            print(f"FAIL {path}: {len(wrong)} unit(s) not routed by rule")
            for line in wrong:
                print(f"  {line}")
        else:
            print(f"ok {path}: {len(units(report))} unit(s) routed by rule")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
