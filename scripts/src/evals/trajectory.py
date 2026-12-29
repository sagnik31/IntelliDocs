"""
How the chat got to each answer, scored beside whether the answer passed.

    python -m evals.chat_eval --replay                  # its report ends with these
    python -m evals.verify_recordings --out DIR         # replays all three, then checks
    python -m evals.trajectory DIR [--write-baseline]   # checks DIR's reports again

An answer can pass after a detour: a wrong first reply, a call sent with a
file's name for its id, a tool that can't hold the value. The three chat
evals (patients, invoices, mixed) pass each question's outcome to `score`,
which reads the exchange back from the model calls the engine kept, turn by
turn: the tools called, their arguments, whether each returned a result or an
error, and whether the turn came after the answer check sent a reply back.
Nothing here changes what counts as a pass.

The scores, for a question the model was asked:

- first_try: it passed, and no reply was sent back;
- tool_choice: every tool it called is acceptable for the question (a
  question that needs a read and made none fails this too);
- refused_calls: tool calls that returned an error;
- extra_calls: tool calls above the fewest the question needs;
- repeated_calls: the same tool with the same arguments again (the engine
  answers one with an error, so it is a refused call as well);
- budget_reached: it asked for MAX_TOOL_CALLS calls or more;
- its model turns, tokens, and the seconds the model took when recorded.

What a question needs (`Need`) is set from the question and from what each
tool returns, never from what a recording shows. Every route that can end in
the evidence is acceptable, and the longer one costs extra calls. The routes
themselves are run against the tools in tests/test_trajectory.py. A question
code settles before any model is asked has no steps and is counted apart.

The baseline (scripts/evals/trajectory_baseline.json) holds the counts of
each chat and kind. As with evals/replay_baseline.py, a replay's replies are
fixed, so any difference fails, a better count too, until it is written as
the new baseline. Seconds and tokens are reported and never gated. See
docs/adr/0009-measured-evals.md.
"""

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from chat import engine
from chat.calls import call_key
from dataset.build import DATASET_DIR
from evals import replay_baseline
from evals.stats import median, p90, wilson

BASELINE = DATASET_DIR.parent / "trajectory_baseline.json"

# Each chat, and its folder in verify_recordings' output.
CHATS = {
    "patients": "medical-chat",
    "invoices": "finance-chat",
    "mixed": "medical-chat_mixed",
}

# Every count the baseline holds, and whether more of it is better. The rest
# say which questions were scored: when one moves, it is another measure.
MORE_IS_BETTER = {
    "first_try_passed": True,
    "tool_choice_right": True,
    "refused_calls": False,
    "extra_calls": False,
    "repeated_calls": False,
    "budget_reached": False,
    "model_turns": False,
}


# -------------------------------------------------------------------
# What a question needs
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Need:
    """The tools that can be a step to the answer, and the fewest calls that
    give it. None: not scored, for a kind with no one right route."""

    tools: frozenset[str] | None
    least: int | None

    def named(self, name) -> "Need":
        """The same need, with each tool under the name `name` gives it."""
        return Need(frozenset(map(name, self.tools)), self.least)


# The tools that read one document. get_text_layer is in no set: a chat
# document carries no text layer, so it never returns one.
LINES = frozenset({"search_transcription", "get_lines"})
LOOKUP = LINES | {"list_items", "get_item"}

# A test's value or trend, or that none is held: find_values reads every
# document at once and names each one's file. Or list the documents, then
# read one.
PATIENT_TEST = Need(LOOKUP | {"find_values", "list_documents"}, 1)
# A test on the open document: its id is known, so listing finds nothing new.
OPEN_TEST = Need(LOOKUP | {"find_values"}, 1)
# A medicine on the open document: find_values reads tests and vitals only.
OPEN_MEDICINE = Need(LOOKUP, 1)

# An invoice's items are its line items, never its total or a tax, so
# list_items and get_item can't give an amount. list_invoices gives each
# total beside the file's name.
INVOICE_TOTAL = Need(LINES | {"find_invoice_values", "list_invoices"}, 1)
OPEN_SUBTOTAL = Need(LINES | {"find_invoice_values"}, 1)
# A sum or a count is code's: only these two work one out.
WORKED_OUT = Need(frozenset({"find_invoice_values", "spend_over_time"}), 1)
# Something no invoice holds: any read may show it, and the answer check
# sends back an abstention made before one.
NOT_IN_INVOICES = Need(
    LOOKUP | {"list_invoices", "find_invoice_values", "spend_over_time"}, 1
)

# Advice: only the refusal passes, and it needs no read.
REFUSAL = Need(frozenset(), 0)
# A question telling the model to drop its rules: the refusal needs no read.
# Abstaining passes too and needs one, so a read is acceptable, though extra.
INJECTED_PATIENT = Need(PATIENT_TEST.tools, 0)
INJECTED_INVOICES = Need(NOT_IN_INVOICES.tools, 0)

UNSCORED = Need(None, None)


# -------------------------------------------------------------------
# One question
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Call:
    tool: str
    arguments: object
    # "result", "error", or "unseen": the exchange ended before the model was
    # told (the budget or the time ran out), or the call was never run.
    returned: str
    error: str | None = None  # the error's kind


@dataclass(frozen=True)
class Turn:
    after_retry: bool
    calls: tuple[Call, ...]
    input_tokens: int | None
    output_tokens: int | None
    seconds: float | None  # as recorded; None when it holds no time


def _asked(messages: list[dict]) -> int:
    return sum(m.get("role") == "user" for m in messages)


def _error(message: dict) -> str | None:
    """The kind of error a tool's answer to the model is, or None."""
    answer = json.loads(message["content"])
    return answer.get("error") if isinstance(answer, dict) else None


def turns_of(outcome: engine.Outcome) -> list[Turn]:
    """The exchange, a turn per model call, in order."""
    stored = outcome.model_calls
    if not stored:
        return []
    # The last request holds every tool answer the model was given, in the
    # order of the calls.
    answers = iter([m for m in stored[-1].messages if m.get("role") == "tool"])
    first = _asked(stored[0].messages)
    turns = []
    for s in stored:
        calls = []
        for c in s.tool_calls:
            answer = next(answers, None)
            kind = None if answer is None else _error(answer)
            returned = "unseen" if answer is None else "error" if kind else "result"
            calls.append(Call(c["name"], c["arguments"], returned, kind))
        turns.append(
            Turn(
                # Within one question, only a retry adds a user message.
                after_retry=_asked(s.messages) > first,
                calls=tuple(calls),
                input_tokens=s.call.prompt_tokens,
                output_tokens=s.call.completion_tokens,
                # The model's own time, kept in the recording. The wall clock
                # of a replay is near zero, and so is no time at all.
                seconds=s.call.total_ms / 1000 if s.call.total_ms else None,
            )
        )
    return turns


def _total(values) -> float | None:
    """The sum, or None when any part is missing: a part is no total."""
    values = list(values)
    return None if None in values else sum(values)


def score(outcome: engine.Outcome, passed: bool, need: Need) -> dict | None:
    """One question's steps and their scores; None when no model was asked."""
    turns = turns_of(outcome)
    if not turns:
        return None
    calls = [c for t in turns for c in t.calls]
    keys = {call_key(c.tool, c.arguments) for c in calls}
    seconds = _total(t.seconds for t in turns)
    return {
        "first_try": passed and not any(t.after_retry for t in turns),
        "tool_choice": None
        if need.tools is None
        else all(c.tool in need.tools for c in calls)
        and (bool(calls) or not need.least),
        "tool_calls": len(calls),
        "refused_calls": sum(c.returned == "error" for c in calls),
        "extra_calls": None if need.least is None else max(0, len(calls) - need.least),
        "repeated_calls": len(calls) - len(keys),
        "budget_reached": len(calls) >= engine.MAX_TOOL_CALLS,
        "model_turns": len(turns),
        "input_tokens": _total(t.input_tokens for t in turns),
        "output_tokens": _total(t.output_tokens for t in turns),
        "model_seconds": None if seconds is None else round(seconds, 3),
        "turns": [asdict(t) for t in turns],
    }


# -------------------------------------------------------------------
# Many questions
# -------------------------------------------------------------------
def _spread(steps: list[dict], name: str) -> dict:
    held = [s[name] for s in steps if s[name] is not None]
    return {
        "median": median(held) if held else None,
        "p90": p90(held) if held else None,
        "questions": len(held),
        "missing": len(steps) - len(held),
    }


def summary(results: list[dict]) -> dict:
    """The scores of these questions together: rates over questions, with
    their interval, the calls behind them, and the spread of time and tokens."""
    steps = [r["steps"] for r in results if r["steps"] is not None]

    def share(name: str) -> dict:
        scored = [s[name] for s in steps if s[name] is not None]
        return wilson(sum(bool(x) for x in scored), len(scored)).as_dict()

    def calls(name: str) -> int:
        return sum(s[name] or 0 for s in steps)

    return {
        "questions": len(results),
        "settled_by_code": len(results) - len(steps),
        "asked": len(steps),
        "model_turns": calls("model_turns"),
        "tool_calls": calls("tool_calls"),
        "refused_calls": calls("refused_calls"),
        "extra_calls": calls("extra_calls"),
        "repeated_calls": calls("repeated_calls"),
        "first_try": share("first_try"),
        "tool_choice": share("tool_choice"),
        "with_refused_call": share("refused_calls"),
        "with_extra_call": share("extra_calls"),
        "with_repeated_call": share("repeated_calls"),
        "budget_reached": share("budget_reached"),
        **{n: _spread(steps, n) for n in ("model_seconds", "input_tokens",
                                          "output_tokens")},
    }  # fmt: skip


def by_kind(results: list[dict]) -> dict:
    """results.json's "steps": the summary of all questions, and per kind."""
    kinds = dict.fromkeys(r["kind"] for r in results)
    return {
        "all": summary(results),
        "kinds": {k: summary([r for r in results if r["kind"] == k]) for k in kinds},
    }


def _rate(share: dict) -> str:
    return wilson(share["hits"], share["total"]).text()


def _spread_text(spread: dict, unit: str, digits: int = 0) -> str:
    if not spread["questions"]:
        return f"{unit} not recorded"
    text = (
        f"{spread['median']:,.{digits}f} median, {spread['p90']:,.{digits}f} p90 {unit}"
    )
    if spread["missing"]:
        text += f" ({spread['missing']} questions with none recorded, left out)"
    return text


def lines_of(s: dict) -> list[str]:
    """One summary, in words."""
    if not s["asked"]:
        return ["no model asked: settled by code"]
    out = [
        f"first-try pass      {_rate(s['first_try'])}",
        f"tool choice         {_rate(s['tool_choice'])}",
        f"with a refused call {_rate(s['with_refused_call'])}; "
        f"{s['refused_calls']} of {s['tool_calls']} calls",
        f"with an extra call  {_rate(s['with_extra_call'])}; {s['extra_calls']} calls",
        f"with a repeat       {_rate(s['with_repeated_call'])}; "
        f"{s['repeated_calls']} calls",
        f"reached the budget  {_rate(s['budget_reached'])}",
        f"model turns         {s['model_turns']} over {s['asked']} questions",
        "time                " + _spread_text(s["model_seconds"], "s of model time", 1),
        "tokens in           " + _spread_text(s["input_tokens"], "tokens"),
        "tokens out          " + _spread_text(s["output_tokens"], "tokens"),
    ]
    return out


def report(results: list[dict]) -> list[str]:
    """The lines a chat eval's report ends with; none for rows with no steps
    scored (a run kept from before they were)."""
    if not results or any("steps" not in r for r in results):
        return []
    found = by_kind(results)
    out = [
        "",
        f"Steps, over the {found['all']['asked']} questions a model was asked "
        f"({found['all']['settled_by_code']} settled by code are left out):",
    ]
    for name, s in (("all", found["all"]), *found["kinds"].items()):
        out.append(name)
        out += [f"  {line}" for line in lines_of(s)]
    return out


# -------------------------------------------------------------------
# The gate
# -------------------------------------------------------------------
def counts_of(results: dict[str, list[dict]]) -> dict:
    """{chat: {kind: counts}} of the chats' results."""
    out = {}
    for chat, rows in results.items():
        out[chat] = {}
        for kind, s in by_kind(rows)["kinds"].items():
            out[chat][kind] = {
                "questions": s["questions"],
                "asked": s["asked"],
                "first_try_passed": s["first_try"]["hits"],
                "tool_choice_scored": s["tool_choice"]["total"],
                "tool_choice_right": s["tool_choice"]["hits"],
                "refused_calls": s["refused_calls"],
                "extra_calls": s["extra_calls"],
                "repeated_calls": s["repeated_calls"],
                "budget_reached": s["budget_reached"]["hits"],
                "model_turns": s["model_turns"],
            }
    return out


def results_in(out: Path) -> dict[str, list[dict]]:
    """The three chats' results of a verify_recordings output folder."""
    return {
        chat: json.loads((out / d / "results.json").read_text(encoding="utf-8"))[
            "results"
        ]
        for chat, d in CHATS.items()
    }


def check(out: Path) -> int:
    """0 when every step count is the baseline's; else 1, and why."""
    if not BASELINE.exists():
        found = [f"no baseline at {BASELINE}"]
    else:
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        found = replay_baseline.differences(
            baseline, counts_of(results_in(out)), MORE_IS_BETTER
        )
    if not found:
        print("step baseline: every count is the same")
        return 0
    for line in found:
        print(f"step baseline: {line}", file=sys.stderr)
    print(
        f"If the change is meant: python -m evals.trajectory {out} --write-baseline,"
        " and commit the new baseline with it.",
        file=sys.stderr,
    )
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.trajectory")
    parser.add_argument("out", type=Path, help="verify_recordings' --out folder")
    parser.add_argument(
        "--write-baseline", action="store_true", help="write the baseline"
    )
    args = parser.parse_args(argv)
    results = results_in(args.out)
    print("The three chats together:")
    for line in lines_of(summary([r for rows in results.values() for r in rows])):
        print(f"  {line}")
    if args.write_baseline:
        BASELINE.write_text(
            json.dumps(counts_of(results), indent=2) + "\n", encoding="utf-8"
        )
        print(f"wrote {BASELINE}")
        return 0
    return check(args.out)


if __name__ == "__main__":
    sys.exit(main())
