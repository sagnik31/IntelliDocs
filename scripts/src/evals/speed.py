"""
How long the models took and how many tokens they used, from what is
committed: no model is asked and nothing is replayed.

    python -m evals.speed

For the chat, per question: the model's own time and tokens, added up over
the question's recorded calls. A question code settled made no call and is
counted apart. For documents, per document and per primary model: the time
is the live report's, and the tokens and the split of the time into reading
(the prompt) and writing (the reply) are the recordings'. Documents an hour
is one after another, as Ollama on a CPU runs them.

Every time is from one laptop's CPU, on the dates printed beside it. A
replay's own clock says nothing about a model, so a report is read only when
its run is in evals/history, which holds live runs and never a replay. A
missing or zero time is reported missing, never counted as fast
(evals/stats.py). See docs/adr/0009-measured-evals.md.
"""

import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from dataset.build import DATASET_DIR
from evals.cassettes import Cassette, Entry
from evals.stats import spread, spread_text

EVALS = DATASET_DIR.parent
MACHINE = "a laptop CPU, no GPU"


@dataclass(frozen=True)
class Chat:
    cassettes: str
    # The runs that made its recordings: a run reuses the reply to a request
    # that did not change, with the time it took then.
    recorded: str


@dataclass(frozen=True)
class Documents:
    cassettes: str  # one folder per primary model inside
    report: str
    timed: str
    recorded: str


CHATS = {
    "patients": Chat("cassettes/chat/qwen3.5_4b", "2026-12-12 to 2026-12-13"),
    "invoices": Chat("finance/cassettes/chat/qwen3.5_4b", "2026-12-13"),
    "mixed": Chat("cassettes/chat_mixed/qwen3.5_4b", "2026-12-12 to 2026-12-13"),
}
DOCUMENTS = {
    "medical": Documents(
        "cassettes",
        "reports/2026-11-22-suite-e2e",
        "2026-11-22",
        "2026-11-22 to 2026-12-12",
    ),
    "invoices": Documents(
        "finance/cassettes",
        "finance/reports/2026-12-12-finance-e2e-3",
        "2026-12-12, with the times of 2026-12-11 for the replies it reused",
        "2026-12-11 to 2026-12-12",
    ),
}


# -------------------------------------------------------------------
# What the recordings hold
# -------------------------------------------------------------------
def total(entries: list[Entry], name: str) -> int | None:
    """The sum of one of Ollama's figures over these calls, or None when a
    call has none: the rest of them are no total."""
    values = [e.done.get(name) for e in entries]
    return sum(values) if values and all(values) else None


def _seconds(entries: list[Entry], name: str) -> float | None:
    found = total(entries, name)
    return None if found is None else found / 1e9


def of_calls(units: Iterable[list[Entry]]) -> dict:
    """Time and tokens per unit (a question, a document) that made a call."""
    units = list(units)
    asked = [u for u in units if u]
    timed = [
        u
        for u in asked
        if all(
            total(u, n)
            for n in ("total_duration", "prompt_eval_duration", "eval_duration")
        )
    ]
    whole = sum(_seconds(u, "total_duration") for u in timed)

    def share(name: str) -> float | None:
        return sum(_seconds(u, name) for u in timed) / whole if whole else None

    return {
        "units": len(units),
        "asked": len(asked),
        "calls": Counter(e.model for u in asked for e in u),
        "seconds": spread(_seconds(u, "total_duration") for u in asked),
        "input_tokens": spread(total(u, "prompt_eval_count") for u in asked),
        "output_tokens": spread(total(u, "eval_count") for u in asked),
        "reading": share("prompt_eval_duration"),
        "writing": share("eval_duration"),
    }


def units_in(folder: Path) -> list[list[Entry]]:
    """The calls of each question or document recorded in this folder."""
    paths = sorted(folder.glob("*.json"))
    if not paths:
        raise ValueError(f"no recordings in {folder}")
    return [Cassette.load(p).entries for p in paths]


# -------------------------------------------------------------------
# What a live report holds
# -------------------------------------------------------------------
def of_report(folder: Path) -> dict[str, dict]:
    """{primary model: its time per document} of a live run's report."""
    history = folder.parent.parent / "history" / f"{folder.name}.json"
    if not history.exists():
        raise ValueError(
            f"{folder.name} is not a live run ({history} is missing): "
            "a replay's times are not a model's"
        )
    report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
    out = {}
    for model, run in report["models"].items():
        times = [d.get("seconds") for d in run["documents"]]
        held = [t for t in times if t]
        out[model] = {
            "seconds": spread(times),
            "an_hour": 3600 * len(held) / sum(held) if held else None,
        }
    return out


# -------------------------------------------------------------------
# The report
# -------------------------------------------------------------------
def _split(found: dict) -> str:
    if found["reading"] is None:
        return "reading and writing times not recorded"
    return f"{found['reading']:.0%} reading, {found['writing']:.0%} writing"


def _tokens(found: dict) -> list[str]:
    return [
        "tokens in   " + spread_text(found["input_tokens"], "tokens"),
        "tokens out  " + spread_text(found["output_tokens"], "tokens"),
        "model time  " + _split(found),
    ]


def chat_lines(name: str, units: list[list[Entry]], recorded: str) -> list[str]:
    found = of_calls(units)
    return [
        f"{name}: {found['asked']} questions asked of the model, "
        f"{found['units'] - found['asked']} settled by code; recorded {recorded}",
        "  time        " + spread_text(found["seconds"], "s of model time", 1),
        *(f"  {line}" for line in _tokens(found)),
    ]


def document_lines(
    name: str, model: str, timed: dict, units: list[list[Entry]], source: Documents
) -> list[str]:
    found = of_calls(units)
    other = sum(n for m, n in found["calls"].items() if m != model)
    an_hour = timed["an_hour"]
    return [
        f"{name}, {model} first: {found['units']} documents",
        "  time        " + spread_text(timed["seconds"], "s"),
        "  an hour     "
        + ("not recorded" if an_hour is None else f"{an_hour:.1f} documents"),
        f"  timed       {source.timed} ({source.report})",
        *(f"  {line}" for line in _tokens(found)),
        f"  calls       {found['calls'].total()}, {other} of them by the fallback",
        f"  recorded    {source.recorded}",
    ]


def lines(root: Path = EVALS) -> list[str]:
    out = [f"Every time is from {MACHINE}.", "", "Chat, per question"]
    chats = {name: units_in(root / c.cassettes) for name, c in CHATS.items()}
    for name, units in chats.items():
        out += chat_lines(name, units, CHATS[name].recorded)
    pooled = [u for units in chats.values() for u in units]
    out += chat_lines("all three", pooled, "2026-12-12 to 2026-12-13")
    out += ["", "Documents, per document"]
    for name, source in DOCUMENTS.items():
        for model, timed in of_report(root / source.report).items():
            units = units_in(root / source.cassettes / model.replace(":", "_"))
            out += document_lines(name, model, timed, units, source)
    return out


def main() -> int:
    print("\n".join(lines()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
