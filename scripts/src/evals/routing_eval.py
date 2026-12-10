"""
The routing eval: the whole cascade, rules and then the router model
(pipeline/route.py), on two sets that are never added together. Run from
scripts/src:

    python -m evals.routing_eval             # the rules alone, and what a live run would embed
    python -m evals.routing_eval --live      # ask the router model; record its vectors
    python -m evals.routing_eval --replay    # decide from the recording

- **routing set**: every single-domain run of the routing fault check
  (evals/routing_faultcheck.py), clean and faulted. The router model's floor
  and margin were chosen on it, so it shows that they still hold, not how
  the router does on new documents.
- **held-out set**: scripts/evals/routing/heldout.json, clean. Nothing is
  tuned on it.

Each run is right or wrong, by rule or by the model, or left to a person.
A single document a rule finds mixed is left to a person too.

A live run records the examples' call and one call for each run the rules
leave (scripts/evals/routing/cassettes/<model>.json). It then embeds every
run once more, outside the recording, and writes each one's scores, never
its text, to scripts/evals/routing/reports/<label>.json: from them it
prints the largest lead of a wrong first choice, and what each margin would
decide. The eval never changes the thresholds. In a live run no answer from
the model is an outage, not a document left to a person: the run stops with
exit 3 and saves nothing.

A replay exits 2 when a request has no recording and 1 when the model's
decision on a run of the routing set is wrong. Errors on the held-out set
are reported, not gated: a gate would invite tuning on it. With nothing
recorded it says so and exits 0.
See docs/adr/0019-intellidocs-routing-filing-and-folders.md.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import config
import llm
from evals import routing_faultcheck as faultcheck
from evals.cassettes import Cassette, CassetteMiss, RecordingClient, ReplayClient
from evals.stats import wilson
from pipeline import route
from pipeline.route import PageText, RouteInput

HELDOUT_FILE = faultcheck.SET_DIR / "heldout.json"
CASSETTE_DIR = faultcheck.SET_DIR / "cassettes"
REPORT_DIR = faultcheck.SET_DIR / "reports"

ROUTING, HELDOUT = "routing", "heldout"
TITLES = {ROUTING: "Routing set", HELDOUT: "Held-out set"}

RIGHT_RULE, RIGHT_MODEL = "right_by_rule", "right_by_model"
WRONG_RULE, WRONG_MODEL = "wrong_by_rule", "wrong_by_model"
LEFT = "left_to_a_person"
OUTCOMES = (RIGHT_RULE, RIGHT_MODEL, WRONG_RULE, WRONG_MODEL, LEFT)

# The margins a live run says the effect of.
MARGINS = tuple(n / 100 for n in range(0, 21, 2))


class Outage(RuntimeError):
    """The router model gave no answer; that is no measurement."""


@dataclass(frozen=True)
class Case:
    """One routing to make, and the domain it should give."""

    set: str
    id: str
    fault: str
    expected: str
    input: RouteInput


def routing_cases() -> list[Case]:
    """The routing set's single-domain runs (a join has no one domain)."""
    out: list[Case] = []
    seen: Counter = Counter()
    runs = faultcheck.runs(faultcheck.load(), faultcheck.manifest()["distractors"])
    for run in runs:
        if run.expected == route.MIXED:
            continue
        name = f"{run.ids[0]}/{run.fault}"
        seen[name] += 1  # a document of no pack has one distractor per pack
        if seen[name] > 1:
            name += f"-{seen[name]}"
        out.append(Case(ROUTING, name, run.fault, run.expected, RouteInput(run.pages)))
    return out


def heldout_cases(path: Path = HELDOUT_FILE) -> list[Case]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        Case(
            HELDOUT,
            d["id"],
            "clean",
            d["domain"],
            RouteInput(tuple(PageText(tuple(lines)) for lines in d["pages"])),
        )
        for d in data["documents"]
    ]


def build_cases() -> list[Case]:
    return routing_cases() + heldout_cases()


# -------------------------------------------------------------------
# The cascade
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Result:
    case: Case
    outcome: str
    decision: route.RouteDecision


def outcome_of(expected: str, decision: route.RouteDecision) -> str:
    if decision.decided_by is None or decision.outcome in (
        route.MIXED,
        route.UNDECIDED,
    ):
        return LEFT
    right = decision.outcome == expected
    if decision.decided_by == route.RULE:
        return RIGHT_RULE if right else WRONG_RULE
    return RIGHT_MODEL if right else WRONG_MODEL


def answering(embed: route.Embedder) -> route.Embedder:
    """The embedder, its missing answer an Outage."""

    def ask(text: str) -> route.RouteDecision:
        answer = embed(text)
        if answer is None:
            raise Outage(f"{config.ROUTER_MODEL} gave no answer")
        return answer

    return ask


def run(cases: list[Case], embed: route.Embedder | None) -> list[Result]:
    out = []
    for case in cases:
        decision = route.decide(case.input, embed=embed)
        out.append(Result(case, outcome_of(case.expected, decision), decision))
    return out


@contextlib.contextmanager
def model_client(client):
    """`client` as the models' client, with no vector or digest of another."""
    before = llm._client
    route._VECTORS.clear()
    llm.forget_digests()
    llm._client = client
    try:
        yield
    finally:
        llm._client = before
        route._VECTORS.clear()
        llm.forget_digests()


# -------------------------------------------------------------------
# The margin table
# -------------------------------------------------------------------
def scored(results: list[Result]) -> list[dict]:
    """Every run's scores from the model, the rules' decisions aside. No text."""
    ask = answering(route.ModelEmbedder())
    return [
        {
            "set": r.case.set,
            "id": r.case.id,
            "fault": r.case.fault,
            "expected": r.case.expected,
            "outcome": r.outcome,
            "scores": ask(r.case.input.text()).evidence.scores,
        }
        for r in results
    ]


def first_choice(scores: dict[str, float]) -> tuple[str, float]:
    """The domain with the best score, and its lead over the second."""
    best = max(scores, key=lambda d: scores[d])
    return best, round(route.by_embedding(scores, floor=0.0, margin=0.0)[1], 4)


def largest_wrong_lead(rows: list[dict]) -> tuple[float, str] | None:
    """The largest lead of a wrong first choice and its run, or None."""
    wrong = []
    for row in rows:
        best, lead = first_choice(row["scores"])
        if best != row["expected"]:
            wrong.append((lead, row["id"]))
    return max(wrong) if wrong else None


def at_margin(rows: list[dict], margin: float, floor: float) -> tuple[int, int]:
    """How many of the runs the model would decide right, and wrong."""
    right = wrong = 0
    for row in rows:
        best, lead = first_choice(row["scores"])
        if row["scores"][best] >= floor and lead >= margin:
            right += best == row["expected"]
            wrong += best != row["expected"]
    return right, wrong


def margin_text(rows: list[dict], floor: float) -> str:
    """Per set: the runs the rules leave, which the margin decides in use,
    and every run, as if there were no rules."""
    lines = [f"What each margin would decide (floor {floor:.2f})"]
    for name, title in TITLES.items():
        every = [r for r in rows if r["set"] == name]
        if not every:
            continue
        rest = [r for r in every if r["outcome"] in (RIGHT_MODEL, WRONG_MODEL, LEFT)]
        worst = largest_wrong_lead(every)
        said = "none" if worst is None else f"{worst[0]:.4f} ({worst[1]})"
        lines += [
            "",
            f"{title}: largest lead of a wrong first choice: {said}",
            f"| Margin | Left by the rules ({len(rest)}): right, wrong "
            f"| Every run ({len(every)}): right, wrong |",
            "| --- | --- | --- |",
        ]
        for margin in MARGINS:
            cells = [
                "{}, {}".format(*at_margin(some, margin, floor))
                for some in (rest, every)
            ]
            lines.append(f"| {margin:.2f} | {cells[0]} | {cells[1]} |")
    return "\n".join(lines)


# -------------------------------------------------------------------
# The report
# -------------------------------------------------------------------
def counts(results: list[Result]) -> dict[str, int]:
    found = Counter(r.outcome for r in results)
    return {o: found[o] for o in OUTCOMES}


def set_text(results: list[Result], name: str) -> str:
    of_set = [r for r in results if r.case.set == name]
    lines = [
        f"{TITLES[name]}: {len(of_set)} runs",
        "| Domain | Right | by rule, model | Wrong | by rule, model | Left to a person |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    groups = {
        d: [r for r in of_set if r.case.expected == d]
        for d in faultcheck.domain_names()
    }
    for label, rows in (*groups.items(), ("all", of_set)):
        c, n = counts(rows), len(rows)
        right = wilson(c[RIGHT_RULE] + c[RIGHT_MODEL], n).text()
        wrong = wilson(c[WRONG_RULE] + c[WRONG_MODEL], n).text()
        lines.append(
            f"| {label} | {right} | {c[RIGHT_RULE]}, {c[RIGHT_MODEL]} "
            f"| {wrong} | {c[WRONG_RULE]}, {c[WRONG_MODEL]} "
            f"| {wilson(c[LEFT], n).text()} |"
        )
    for r in of_set:
        if r.outcome in (WRONG_RULE, WRONG_MODEL):
            lines.append(
                f"{r.outcome}: {r.case.id} expected {r.case.expected}, "
                f"given {r.decision.outcome}"
            )
    if name == HELDOUT:
        left = [r.case.id for r in of_set if r.outcome == LEFT]
        if left:
            lines.append("left to a person: " + ", ".join(left))
    return "\n".join(lines)


def print_sets(results: list[Result]) -> None:
    for name in TITLES:
        print(set_text(results, name) + "\n")


# -------------------------------------------------------------------
# The modes
# -------------------------------------------------------------------
def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9.-]", "_", name)


def cassette_file(model: str, root: Path) -> Path:
    return root / f"{slug(model)}.json"


def rules_only(cases: list[Case]) -> int:
    results = run(cases, None)
    print("The rules alone; what they leave goes to the router model in a live run.\n")
    print_sets(results)
    examples = sum(len(texts) for texts in route.load_examples().values())
    left = sum(r.decision.deferred for r in results)
    print(
        f"A live run embeds {examples} examples in one call, the {left} runs the "
        f"rules leave, which it records, and all {len(cases)} runs once more for "
        f"the margin table: {1 + left + len(cases)} calls of {config.ROUTER_MODEL}. "
        "--live asks it, --replay the recording."
    )
    return 0


def live(cases: list[Case], label: str, cassettes: Path, reports: Path) -> int:
    model = config.ROUTER_MODEL
    inner, cassette = llm._client, Cassette()
    llm.forget_digests()
    digest = llm.model_digest(model)
    if digest is None:
        print(f"FAIL: no installed digest for {model}; is Ollama running and the "
              "model pulled?", file=sys.stderr)  # fmt: skip
        return 2
    started = time.monotonic()
    try:
        with model_client(RecordingClient(inner, cassette)):
            results = run(cases, answering(route.ModelEmbedder()))
            # Outside the recording: the examples' vectors are already here.
            llm._client = inner
            rows = scored(results)
    except Outage as e:
        print(f"STOPPED: {e}; nothing was saved. Run it again.", file=sys.stderr)
        return 3
    print_sets(results)
    held = route.thresholds_for(model)
    print(margin_text(rows, held.floor if held else 0.0))
    prefix = route.task_prefix(model)
    data = {
        "label": label,
        "model": model,
        "digest": digest,
        "examples_hash": route.examples_hash(route.load_examples(), prefix),
        "floor": held.floor if held else None,
        "margin": held.margin if held else None,
        "seconds": round(time.monotonic() - started, 1),
        "runs": rows,
    }
    path = cassette_file(model, cassettes)
    cassette.save(path)
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / f"{slug(label)}.json"
    report.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    size = path.stat().st_size / 1e6
    print(f"\nwrote {path} ({len(cassette.entries)} calls, {size:.2f} MB)")
    print(f"wrote {report}")
    return 0


def replay(cases: list[Case], cassettes: Path) -> int:
    model = config.ROUTER_MODEL
    path = cassette_file(model, cassettes)
    if not path.exists():
        print(
            f"routing: no cassette yet. {model} has not been asked ({path}); a "
            "live run records its vectors."
        )
        return 0
    try:
        with model_client(ReplayClient(Cassette.load(path))):
            results = run(cases, answering(route.ModelEmbedder()))
    except CassetteMiss as e:
        print(f"FAIL replay: {e}", file=sys.stderr)
        return 2
    except Outage as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return 3
    print_sets(results)
    wrong = [r for r in results if r.case.set == ROUTING and r.outcome == WRONG_MODEL]
    if wrong:
        print(f"FAILED: {len(wrong)} wrong decisions by the model on the routing set")
        return 1
    print("PASSED: no wrong decision by the model on the routing set")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.routing_eval")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="ask the model; record")
    mode.add_argument("--replay", action="store_true", help="decide from the cassette")
    parser.add_argument("--label", help="the live report's name (default: date, model)")
    parser.add_argument("--cassettes", type=Path, default=CASSETTE_DIR)
    parser.add_argument("--reports", type=Path, default=REPORT_DIR)
    args = parser.parse_args(argv)
    cases = build_cases()
    if args.live:
        label = args.label or f"{time.strftime('%Y-%m-%d')}-{config.ROUTER_MODEL}"
        return live(cases, label, args.cassettes, args.reports)
    if args.replay:
        return replay(cases, args.cassettes)
    return rules_only(cases)


if __name__ == "__main__":
    sys.exit(main())
