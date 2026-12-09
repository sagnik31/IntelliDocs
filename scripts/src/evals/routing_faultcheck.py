"""
The routing fault check: the router's rules run over the routing eval set
(scripts/evals/routing/), each document clean and with faults, and the
result is held to a committed baseline. Run from scripts/src:

    python -m evals.routing_faultcheck            # the gate; exit 1 on a failure
    python -m evals.routing_faultcheck --write-baseline

The embedding step is replaced by "no answer", so a document the rules
can't decide goes to a person. Each run ends one way:

- `rule_right`: a rule decided the expected domain;
- `rule_wrong`: a rule decided another domain;
- `deferred`: no rule decided (the embedding step or a person will), or a
  single document was found mixed (a person chooses);
- `mixed_found` / `mixed_missed`: two documents of different domains joined
  into one were found mixed, or a rule gave them one domain.

The gate fails on any `rule_wrong` (a rule that names the wrong domain sends
a document to the wrong checks, and nothing after it would notice), on any
`mixed_missed`, when a fault class's safe rate (everything but a wrong or
missed decision) or a clean class's rule coverage drops below the baseline,
and, once switched on, when a document behind the recorded replays isn't
decided by rule as its domain. This works on the expected transcriptions; a
replay reads each model's recorded transcription, so the replays' own route
check is the exact gate for those. See
docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path

import pymupdf

import domains
from pipeline import route
from pipeline.route import PageText, RouteInput

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"
SET_DIR = EVALS_DIR / "routing"
BASELINE = EVALS_DIR / "routing_faultcheck_baseline.json"

# Every document behind the recorded replays must be decided by rule as its
# domain. Off until the packs offer routing rules.
RECORDED_GATE = False

TRUNCATE_AT = 300
HEADER_LINES = 12  # at most this many lines are dropped as a page's header
MISREAD_LINES = 10  # misreads go into a page's first lines

OUTCOMES = ("rule_right", "rule_wrong", "deferred", "mixed_found", "mixed_missed")
FAULTS = (
    "header_dropped",
    "ocr_misreads",
    "distractor",
    "text_layer_missing",
    "text_layer_garbled",
    "truncated",
    "joined",
)


# The set ---------------------------------------------------------------
@dataclass(frozen=True)
class Document:
    id: str
    domain: str
    kind: str
    recorded: bool
    pages: tuple[PageText, ...]

    @property
    def klass(self) -> str:
        return f"{self.domain}/{self.kind}"


@cache
def manifest(set_dir: Path = SET_DIR) -> dict:
    return json.loads((set_dir / "manifest.json").read_text(encoding="utf-8"))


def _pages_of(markdown: str) -> list[tuple[str, ...]]:
    parts = re.split(r"^<!-- page \d+ -->\n", markdown, flags=re.MULTILINE)
    return [tuple(p.rstrip("\n").split("\n")) for p in parts[1:]]


def _text_layers(path: Path) -> list[str]:
    with pymupdf.open(path) as pdf:
        return [page.get_text() for page in pdf]


@cache
def load(set_dir: Path = SET_DIR) -> tuple[Document, ...]:
    """Every document of the set, as the router reads it."""
    evals = set_dir.parent
    docs = []
    for entry in manifest(set_dir)["documents"]:
        md = (evals / entry["transcription"]).read_text(encoding="utf-8")
        lines = _pages_of(md)
        layers: list[str | None] = [None] * len(lines)
        if entry["has_text_layer"]:
            layers = list(_text_layers(evals / entry["file"]))
            if len(layers) != len(lines):
                raise ValueError(f"{entry['id']}: text layer and transcription differ")
        pages = tuple(PageText(ln, t) for ln, t in zip(lines, layers))
        docs.append(
            Document(
                entry["id"], entry["domain"], entry["kind"], entry["recorded"], pages
            )  # fmt: skip
        )
    return tuple(docs)


def domain_names() -> tuple[str, ...]:
    """Every domain a document may be routed to: each pack's, and other."""
    return (*domains.names(), "other")


# The faults ------------------------------------------------------------
def _nonblank(lines: Iterable[str]) -> list[int]:
    return [i for i, s in enumerate(lines) if s.strip()]


def _drop_first(text: str, n: int) -> str:
    lines = text.split("\n")
    keep = _nonblank(lines)[n:]
    start = keep[0] if keep else len(lines)
    return "\n".join(lines[start:])


def _header_length(lines: tuple[str, ...]) -> int:
    """Non-blank lines before the page's first heading or table, at most 12."""
    count = 0
    for line in lines:
        if line.startswith(("## ", "|")):
            return min(count, HEADER_LINES)
        if line.strip():
            count += 1
    return min(6, count)


def header_dropped(page: PageText) -> PageText:
    n = _header_length(page.lines)
    lines = tuple(_drop_first("\n".join(page.lines), n).split("\n"))
    layer = None if page.text_layer is None else _drop_first(page.text_layer, n)
    return PageText(lines, layer)


_MISREAD = str.maketrans({"O": "0", "l": "1"})


def _misread_line(line: str) -> str:
    line = line.translate(_MISREAD).replace("m", "rn")
    return line.replace(" ", "", 1)


def _misread_text(text: str) -> str:
    lines = text.split("\n")
    for i in _nonblank(lines)[:MISREAD_LINES]:
        lines[i] = _misread_line(lines[i])
    return "\n".join(lines)


def ocr_misreads(page: PageText) -> PageText:
    lines = tuple(_misread_text("\n".join(page.lines)).split("\n"))
    layer = None if page.text_layer is None else _misread_text(page.text_layer)
    return PageText(lines, layer)


def with_line(page: PageText, line: str) -> PageText:
    layer = None if page.text_layer is None else f"{page.text_layer}\n{line}\n"
    return PageText((*page.lines, "", line), layer)


_JUNK = "~|^`'.,;:"


def garbled(text: str) -> str:
    """A scan's junk text layer: every letter and digit read as a mark."""
    return "".join(_JUNK[ord(c) % len(_JUNK)] if c.isalnum() else c for c in text)


def truncated(pages: tuple[PageText, ...]) -> tuple[PageText, ...]:
    out, left = [], TRUNCATE_AT
    for page in pages:
        if left <= 0:
            break
        text = page.text()[:left]
        left -= len(text) + 1
        out.append(PageText(tuple(text.split("\n")), None))
    return tuple(out)


@dataclass(frozen=True)
class Run:
    """One routing of one (faulted) document, and what it should give."""

    fault: str  # "clean" or one of FAULTS
    ids: tuple[str, ...]
    klass: str
    expected: str  # a domain, or "mixed" for a joined document
    recorded: bool
    pages: tuple[PageText, ...]


def runs(docs: tuple[Document, ...], distractors: Mapping[str, list[str]]) -> list[Run]:
    out = []
    for d in docs:
        base = Run("clean", (d.id,), d.klass, d.domain, d.recorded, d.pages)
        out.append(base)
        first, *rest = d.pages
        out.append(replace(base, fault="header_dropped",
                           pages=(header_dropped(first), *rest)))  # fmt: skip
        out.append(replace(base, fault="ocr_misreads",
                           pages=(ocr_misreads(first), *rest)))  # fmt: skip
        for other in sorted(distractors):
            if other == d.domain:
                continue
            for line in distractors[other]:
                *head, last = d.pages
                out.append(replace(base, fault="distractor",
                                   pages=(*head, with_line(last, line))))  # fmt: skip
        if any(p.text_layer is not None for p in d.pages):
            out.append(replace(base, fault="text_layer_missing",
                               pages=tuple(PageText(p.lines) for p in d.pages)))  # fmt: skip
            out.append(replace(base, fault="text_layer_garbled", pages=tuple(
                PageText(p.lines, None if p.text_layer is None else garbled(p.text_layer))
                for p in d.pages)))  # fmt: skip
        out.append(replace(base, fault="truncated", pages=truncated(d.pages)))
    out += joined(docs)
    return out


def joined(docs: tuple[Document, ...]) -> list[Run]:
    """
    Documents of two packs' domains joined, the first one's pages first:
    every document of either domain is in at least one join.
    """
    packs = sorted(domains.names())
    by_domain = {p: [d for d in docs if d.domain == p] for p in packs}
    out = []
    for i, a in enumerate(packs):
        for b in packs[i + 1 :]:
            firsts, seconds = by_domain[a], by_domain[b]
            if not firsts or not seconds:
                continue
            for n in range(max(len(firsts), len(seconds))):
                d, e = firsts[n % len(firsts)], seconds[n % len(seconds)]
                out.append(Run("joined", (d.id, e.id), f"{a}+{b}", route.MIXED, False,
                               (*d.pages, *e.pages)))  # fmt: skip
    return out


# Scoring ---------------------------------------------------------------
def outcome_of(run: Run, decision: route.RouteDecision) -> str:
    by_rule = decision.decided_by == route.RULE
    if run.expected == route.MIXED:
        if not by_rule:
            return "deferred"
        return "mixed_found" if decision.outcome == route.MIXED else "mixed_missed"
    if not by_rule or decision.outcome == route.MIXED:
        return "deferred"
    return "rule_right" if decision.outcome == run.expected else "rule_wrong"


@dataclass
class Report:
    rows: list[tuple[Run, str]] = field(default_factory=list)

    def counts(self, keep: Callable[[Run], bool]) -> dict[str, int]:
        found = dict.fromkeys(OUTCOMES, 0)
        for run, outcome in self.rows:
            if keep(run):
                found[outcome] += 1
        return found

    def summary(self) -> dict:
        clean: dict[str, dict] = {}
        for run, outcome in self.rows:
            if run.fault == "clean":
                c = clean.setdefault(run.klass, {"documents": 0, "rule_right": 0})
                c["documents"] += 1
                c["rule_right"] += outcome == "rule_right"
        faults: dict[str, dict] = {}
        for run, outcome in self.rows:
            if run.fault != "clean":
                f = faults.setdefault(run.fault,
                                      {"runs": 0, "safe": 0, "rule_right": 0})  # fmt: skip
                f["runs"] += 1
                f["safe"] += outcome not in ("rule_wrong", "mixed_missed")
                f["rule_right"] += outcome in ("rule_right", "mixed_found")
        recorded = [o for r, o in self.rows if r.fault == "clean" and r.recorded]
        return {
            "clean": dict(sorted(clean.items())),
            "faults": {k: faults[k] for k in FAULTS if k in faults},
            "recorded": {
                "documents": len(recorded),
                "rule_right": recorded.count("rule_right"),
            },
        }

    def failures(self, kind: str) -> list[tuple[Run, str]]:
        return [(r, o) for r, o in self.rows if o == kind]


def run(
    docs: tuple[Document, ...] | None = None,
    *,
    rules: Mapping[str, route.RuleFn] | None = None,
    distractors: Mapping[str, list[str]] | None = None,
) -> Report:
    """Route every run of the set with the packs' rules (or the given ones)."""
    docs = load() if docs is None else docs
    distractors = manifest()["distractors"] if distractors is None else distractors
    report = Report()
    for r in runs(docs, distractors):
        decision = route.decide(RouteInput(r.pages), rules=rules, embed=None)
        report.rows.append((r, outcome_of(r, decision)))
    return report


def _rate(n: int, d: int) -> float:
    return n / d if d else 1.0


def gate(
    report: Report, baseline: dict, *, recorded_gate: bool = RECORDED_GATE
) -> list[str]:
    """Every reason the run fails, or none."""
    reasons = []
    for r, _ in report.failures("rule_wrong"):
        reasons.append(
            f"rule_wrong: {'+'.join(r.ids)} ({r.fault}) expected {r.expected}"
        )
    for r, _ in report.failures("mixed_missed"):
        reasons.append(f"mixed_missed: {'+'.join(r.ids)}")
    now = report.summary()
    for klass, base in baseline.get("clean", {}).items():
        got = now["clean"].get(klass, {"documents": 0, "rule_right": 0})
        if _rate(got["rule_right"], got["documents"]) < _rate(
            base["rule_right"], base["documents"]
        ):
            reasons.append(
                f"clean {klass}: rule coverage {got['rule_right']}/{got['documents']}"
                f" below the baseline {base['rule_right']}/{base['documents']}"
            )
    for fault, base in baseline.get("faults", {}).items():
        got = now["faults"].get(fault, {"runs": 0, "safe": 0})
        if _rate(got["safe"], got["runs"]) < _rate(base["safe"], base["runs"]):
            reasons.append(
                f"fault {fault}: safe {got['safe']}/{got['runs']}"
                f" below the baseline {base['safe']}/{base['runs']}"
            )
    if recorded_gate:
        for r, o in report.rows:
            if r.fault == "clean" and r.recorded and o != "rule_right":
                reasons.append(f"recorded {r.ids[0]}: {o}, not decided by rule")
    return reasons


def print_report(report: Report, out=sys.stdout) -> None:
    s = report.summary()
    print("Routing fault check (rules only; the embedding step answers nothing)",
          file=out)  # fmt: skip
    print("\nClean documents: rule coverage by class", file=out)
    for klass, c in s["clean"].items():
        print(f"  {klass:<40} {c['rule_right']:>3}/{c['documents']:<3}", file=out)
    print("\nFaults: safe (not wrong) and decided by rule", file=out)
    for fault, f in s["faults"].items():
        print(f"  {fault:<22} safe {f['safe']:>4}/{f['runs']:<4}"
              f" by rule {f['rule_right']:>4}", file=out)  # fmt: skip
    total = report.counts(lambda r: True)
    print("\nOutcomes: " + ", ".join(f"{k} {v}" for k, v in total.items()), file=out)
    rec = s["recorded"]
    print(f"Recorded documents decided by rule: {rec['rule_right']}/{rec['documents']}"
          f" (gate {'on' if RECORDED_GATE else 'off'})", file=out)  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write-baseline", action="store_true",
                        help="write the committed baseline from this run")  # fmt: skip
    args = parser.parse_args(argv)
    for d in load():
        if d.domain not in domain_names():
            raise SystemExit(f"{d.id}: unknown domain {d.domain!r}")
    report = run()
    print_report(report)
    if args.write_baseline:
        BASELINE.write_text(json.dumps(report.summary(), indent=2) + "\n",
                            encoding="utf-8")  # fmt: skip
        print(f"\nwrote {BASELINE}")
        return 0
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    reasons = gate(report, baseline)
    if reasons:
        print("\nFAILED", *reasons, sep="\n  ")
        return 1
    print("\nPASSED: no wrong rule decision, no missed join, at or above the baseline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
