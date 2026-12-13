"""
The repair eval: the fixed re-parse and the tool repair on the same
faulted parses (evals/repair_cases.py), for each model.

    python -m evals.repair --live   [--model M ...] [--variant fixed|tools|both]
                                    [--subset core|extended|all] [--cases id,id]
    python -m evals.repair --replay [same options]
    python -m evals.repair --pack finance ...   # the finance pack's
                                                # (evals/finance_repair.py)

Each case starts where the graph would be after a parse with that fault:
the answer key's pages (with their text layers), the faulted parse in
parts, and validate's error findings. Then the graph's own repair and
validate nodes run under its own routing, with the model as the primary,
until the validators find no error or the model's attempts are used (the
first parse plus two repairs). The fallback is not run: the comparison
is of one model's repairs. INTELLIDOCS_REPAIR is set per variant.

Per model and variant the report gives: cases repaired (no error left,
with a Wilson interval), repairs per case, model calls, tokens and seconds
per repair, unsafe errors after repair (invented or changed clinical
values, scored against the clean answer key), and for the tool repair the
tool calls: by tool, malformed, unknown, not found, numbers sent as text,
over the per-turn limit, and whether the fix came in a reading turn.
`verdict` says which variant the numbers support per model, safety
first. The tool repair counts only if the model made at least one tool
call in it; then fewer unsafe errors left wins, on a tie more cases
repaired wins, and on a tie the tool repair wins unless it is slower per
repair. It never changes the default. "Slower" is in model seconds: the recorded seconds of the model calls each
repair made (each cassette entry's time), so a live run, its replay and a
run that reuses its replies give the same verdict. The wall-clock seconds
are reported beside them, for information.

A run saves its progress after each (model, variant, case) and carries on
with `--resume <label>`; an outage of every model stops it instead of being
scored as an unrepaired case (evals/progress.py).

Like evals.run, a live run records cassettes (cassettes/repair/<variant>/
<model>/<case>.json) and is kept: its report goes to the committed
reports/<name>/; a replay, or --no-history, goes to the gitignored
results/. A live run of the core subset on both models and both variants
is about 44 repairs of a few minutes each on a CPU: ask before one.
"""

import argparse
import json
import os
import statistics
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import llm
import model_health
from dataset.build import DATASET_DIR
from evals import history, progress, repair_cases
from evals.cassettes import (
    Cassette,
    CassetteMiss,
    LiveRecordings,
    ReplayClient,
    calls_sentence,
    total_calls,
)
from evals.faultcheck import TODAY
from evals.keys import answer_key, split_parse
from evals.run import (
    RESULTS_DIR,
    replay_digests,
    EvalDatabase,
    add_resume_arguments,
    insert_document,
    live_digests,
    open_progress,
    stopped,
)
from evals.score import score_document
from evals.stats import wilson
from observability import start_run
from domains import MEDICAL
from domains.medical import parts
from pipeline import nodes, routing
from pipeline.graph import GRAPH_VERSION
from pipeline.parts import PartResult
from pipeline.state import initial_state
from pipeline.tool_repair import VARIANTS
from domains.medical.validators import Severity

CASSETTE_DIR = DATASET_DIR.parent / "cassettes" / "repair"
UPLOADED_BY = "Eval runner"
REPORT_VERSION = 1


def cassette_path(variant: str, model: str, case_id: str, root: Path = CASSETTE_DIR):
    slug = "".join(c if c.isalnum() or c in "-." else "_" for c in model)
    return root / variant / slug / f"{case_id}.json"


@dataclass
class CaseResult:
    case: str
    fault: str
    split: str
    model: str
    variant: str
    repaired: bool = False
    repairs: int = 0
    errors_before: int = 0
    errors_after: int = 0
    unsafe_before: int = 0
    unsafe_after: int = 0
    stopped_at: str | None = None  # where routing would go next
    seconds: float = 0.0
    error: str | None = None  # an exception that ended the case
    log: list[dict] = field(default_factory=list)  # each part repair's RepairRecord
    # The recorded seconds of the model calls its repairs made (each
    # cassette entry's time); None when the client doesn't count them.
    model_seconds: float | None = None
    # A live case's model calls: {"live", "reused"}; None in a replay.
    calls: dict | None = None


def model_time(client) -> float | None:
    """The recorded seconds of the calls `client` has answered so far (a
    recording, replaying or reusing client's `elapsed`); None for another."""
    elapsed = getattr(client, "elapsed", None)
    return float(elapsed) if isinstance(elapsed, (int, float)) else None


def _errors(state) -> int:
    return sum(f.severity is Severity.ERROR for f in state.get("findings", []))


def seeded_state(document_id: str, case) -> dict:
    """The state after a parse that carries the case's fault, before validate."""
    plan = parts.plan(case.pages, case.doc_type)
    pieces = split_parse(case.parse, plan)
    state = initial_state(
        document_id,
        uploaded_by=UPLOADED_BY,
        expected_patient=case.expected_patient,
        domain=MEDICAL,
    )
    state.update(
        doc_type=case.doc_type,
        transcriptions=list(case.pages),
        part_results=[
            PartResult(
                index=p.index,
                reply=piece.model_dump_json(),
                parse=piece,
                model_role="primary",
            )  # fmt: skip
            for p, piece in zip(plan, pieces)
        ],
        parse=case.parse,
        parse_error=None,
        parse_attempts=1,
        parse_model_role="primary",
    )
    return state


def repair_case(
    rc, case, document_id: str, model: str, variant: str, *, seeded=None, unsafe=None
) -> CaseResult:
    """
    One case through the graph's repair and validate nodes. Another pack
    passes its `seeded` state (document_id, case) and its count of `unsafe`
    errors in a record; the medical pack's are the defaults.
    """
    result = CaseResult(rc.id, rc.fault, rc.split, model, variant)
    seeded = seeded or seeded_state
    if unsafe is None:
        key = answer_key(rc.doc_id)

        def unsafe(record):
            return len(score_document(record, key).unsafe)

    start = time.monotonic()
    # Each repair node's model time: the client's recorded seconds around it.
    # The validate nodes call no model.
    model_seconds: float | None = 0.0
    with start_run(document_id, GRAPH_VERSION, pack=MEDICAL) as run:
        state = seeded(document_id, case)
        state.update(nodes.validate(state))
        result.errors_before = _errors(state)
        result.unsafe_before = unsafe(state["record"])
        step = routing.after_validate(state)
        try:
            while step in ("repair", "validate"):
                node = nodes.repair if step == "repair" else nodes.validate
                before = model_time(llm._client)
                state.update(node(state))
                if node is nodes.repair:
                    after = model_time(llm._client)
                    model_seconds = (
                        None
                        if None in (model_seconds, before, after)
                        else model_seconds + after - before
                    )
                step = (
                    routing.after_parse(state)
                    if node is nodes.repair
                    else routing.after_validate(state)
                )
        except CassetteMiss:
            raise
        except Exception as e:  # the case failed: nothing repaired
            progress.stop_if_infrastructure(e)
            result.error = type(e).__name__
        result.stopped_at = step
        # The record the document would end with: an earlier parse's when a
        # repair made it worse (render does the same in the graph).
        state.update(nodes.best_parse(state))
        result.repairs = state.get("repairs", 0)
        result.errors_after = _errors(state)
        result.repaired = result.error is None and result.errors_after == 0
        result.unsafe_after = unsafe(state["record"])
        result.log = [r.model_dump(mode="json") for r in state.get("repair_log", [])]
        run.finish("checks_passed" if result.repaired else "needs_review")
    result.seconds = round(time.monotonic() - start, 1)
    result.model_seconds = None if model_seconds is None else round(model_seconds, 1)
    return result


@contextmanager
def _as_primary(model: str, variant: str):
    """
    `model` as the primary (the other as the fallback a call may still
    reach on an error, as in the service), the variant set, validator 7's
    day fixed.
    """
    other = llm.FALLBACK_MODEL if model != llm.FALLBACK_MODEL else llm.PRIMARY_MODEL
    saved_models, saved_client, saved_today = (
        dict(llm._MODELS),
        llm._client,
        nodes.today,
    )
    saved_env = os.environ.get("INTELLIDOCS_REPAIR")
    llm._MODELS.update({"primary": model, "fallback": other})
    os.environ["INTELLIDOCS_REPAIR"] = variant
    nodes.today = lambda: TODAY
    try:
        yield
    finally:
        llm._MODELS.clear()
        llm._MODELS.update(saved_models)
        llm._client, nodes.today = saved_client, saved_today
        if saved_env is None:
            os.environ.pop("INTELLIDOCS_REPAIR", None)
        else:
            os.environ["INTELLIDOCS_REPAIR"] = saved_env
        model_health.reset()


def run_cases(
    cases: list,
    *,
    model: str,
    variant: str,
    user_id: str,
    client_for,
    after_case=lambda case_id: None,
    on_unit=lambda case_id, result: None,
    case_parse=None,
    insert=None,
    repair=None,
) -> list[CaseResult]:
    """Each case with `model` and `variant`; `after_case` saves its cassette,
    then `on_unit` keeps its result. Another pack passes its `case_parse`
    (case id), `insert` (user id, dataset document id) and `repair`
    (repair_case's arguments); the medical pack's are the defaults."""
    case_parse = case_parse or repair_cases.case_parse
    insert = insert or insert_document
    repair = repair or repair_case
    results = []
    with _as_primary(model, variant):
        for rc in cases:
            case = case_parse(rc.id)
            model_health.reset()
            llm._client = client_for(rc.id)
            llm._digests.clear()
            document_id = insert(user_id, case.doc_id)
            results.append(repair(rc, case, document_id, model, variant))
            after_case(rc.id)
            on_unit(rc.id, results[-1])
    return results


# -------------------------------------------------------------------
# Report
# -------------------------------------------------------------------
TOOL_COUNTS = ("tool_calls", "malformed", "unknown_tool", "not_found",
               "inexact_types", "over_limit")  # fmt: skip


def _mean(values) -> float | None:
    values = list(values)
    return round(statistics.fmean(values), 1) if values else None


def summarise(results: list[CaseResult]) -> dict:
    """One row: a model and variant over its cases."""
    logs = [r for c in results for r in c.log]
    repairs = sum(c.repairs for c in results)
    row = {
        "cases": len(results),
        "repaired": asdict(wilson(sum(c.repaired for c in results), len(results))),
        "repaired_first_try": sum(c.repaired and c.repairs == 1 for c in results),
        "failed_runs": sum(c.error is not None for c in results),
        "repairs": repairs,
        "repairs_per_case": round(repairs / len(results), 2) if results else None,
        "model_calls_per_repair": round(
            sum(r["model_calls"] for r in logs) / repairs, 2
        )
        if repairs
        else None,
        "tokens_per_repair": round(
            sum(r["prompt_tokens"] + r["completion_tokens"] for r in logs) / repairs
        )
        if repairs
        else None,
        "model_seconds_per_repair": round(
            sum(c.model_seconds for c in results) / repairs, 1
        )
        if repairs and all(c.model_seconds is not None for c in results)
        else None,
        # Wall-clock, for information: a replay or a reused reply takes none.
        "seconds_per_repair": round(sum(r["seconds"] for r in logs) / repairs, 1)
        if repairs
        else None,
        "median_seconds_per_case": round(
            statistics.median(c.seconds for c in results), 1
        )
        if results
        else None,
        "unsafe_before": sum(c.unsafe_before for c in results),
        "unsafe_after": sum(c.unsafe_after for c in results),
        "cases_with_unsafe_after": sum(c.unsafe_after > 0 for c in results),
    }
    calls = total_calls(c.calls for c in results)
    if calls is not None:
        row["calls"] = calls
    if any(r["variant"] == "tools" for r in logs):
        by_tool: dict[str, int] = {}
        for r in logs:
            for name, n in r["by_tool"].items():
                by_tool[name] = by_tool.get(name, 0) + n
        tools = {name: sum(r[name] for r in logs) for name in TOOL_COUNTS}
        calls = tools["tool_calls"]
        tools.update(
            by_tool=dict(sorted(by_tool.items())),
            well_formed_rate=round(
                1 - (tools["malformed"] + tools["unknown_tool"]) / calls, 3
            )
            if calls
            else None,
            turns_per_repair=_mean(r["turns"] for r in logs),
            fix_in_reading_turn=sum(r["fix_turn"] == "reading" for r in logs),
            fix_in_final_turn=sum(r["fix_turn"] == "final" for r in logs),
            part_repairs=len(logs),
        )
        row["tools"] = tools
    return row


def by_fault(results: list[CaseResult]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for c in results:
        d = out.setdefault(c.fault, {"cases": 0, "repaired": 0})
        d["cases"] += 1
        d["repaired"] += c.repaired
    return dict(sorted(out.items()))


def verdict(rows: dict[str, dict]) -> dict:
    """
    Which variant one model's rows support, safety first. The fixed
    re-parse when either row is missing, or when the model made no tool
    call in the tool repair (its numbers then come from the variant's
    prompt, not from tools). Otherwise the variant that leaves fewer unsafe
    errors; on a tie, the one that repairs more cases; on a tie, the tool
    repair unless it is slower per repair. Slower is in recorded model
    seconds, so a replay gives the verdict its live run gave; by the clock
    only when a row has no model seconds (a client that doesn't count them).
    Each reason names the deciding comparison with both numbers.
    """
    fixed, tools = rows.get("fixed"), rows.get("tools")
    if not fixed or not tools:
        return {"supports": "fixed", "why": ["both variants are needed to compare"]}
    if not (tools.get("tools") or {}).get("tool_calls"):
        return {
            "supports": "fixed",
            "why": ["the model made no tool call in the tools variant"],
        }
    t_unsafe, f_unsafe = tools["unsafe_after"], fixed["unsafe_after"]
    if t_unsafe != f_unsafe:
        better = t_unsafe < f_unsafe
        return {
            "supports": "tools" if better else "fixed",
            "why": [
                f"tools left {'fewer' if better else 'more'} unsafe errors "
                f"({t_unsafe} vs {f_unsafe})"
            ],
        }
    t_rep, f_rep = tools["repaired"]["hits"], fixed["repaired"]["hits"]
    if t_rep != f_rep:
        better = t_rep > f_rep
        return {
            "supports": "tools" if better else "fixed",
            "why": [
                f"as many unsafe errors ({t_unsafe}); tools repaired "
                f"{'more' if better else 'fewer'} cases ({t_rep} vs {f_rep})"
            ],
        }
    f_s, t_s = (
        fixed.get("model_seconds_per_repair"),
        tools.get("model_seconds_per_repair"),
    )
    measure = "model seconds"
    if f_s is None or t_s is None:
        f_s, t_s = fixed["seconds_per_repair"], tools["seconds_per_repair"]
        measure = "seconds by the clock"
    tie = f"as many unsafe errors ({t_unsafe}) and cases repaired ({t_rep})"
    if t_s is not None and f_s is not None and t_s > f_s:
        return {
            "supports": "fixed",
            "why": [f"{tie}; tools were slower per repair ({t_s} vs {f_s} {measure})"],
        }
    return {
        "supports": "tools",
        "why": [f"{tie}; tools not slower per repair ({t_s} vs {f_s} {measure})"],
    }


def build_report(label: str, results: list[CaseResult], generated_at=None) -> dict:
    generated_at = generated_at or datetime.now(timezone.utc)
    models: dict[str, dict] = {}
    for model in dict.fromkeys(c.model for c in results):
        rows = {
            v: summarise([c for c in results if c.model == model and c.variant == v])
            for v in VARIANTS
            if any(c.model == model and c.variant == v for c in results)
        }
        faults = {
            v: by_fault([c for c in results if c.model == model and c.variant == v])
            for v in rows
        }
        models[model] = {"rows": rows, "by_fault": faults, "verdict": verdict(rows)}
    report = {
        "version": REPORT_VERSION,
        "kind": "repair",
        "label": label,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "cases": sorted({c.case for c in results}),
        "models": models,
        "results": [asdict(c) for c in results],
    }
    calls = total_calls(c.calls for c in results)
    if calls is not None:
        report["calls"] = calls
    return report


def render_markdown(report: dict) -> str:
    out = [f"# Repair eval: {report['label']}", "",
           f"Generated {report['generated_at']}; {len(report['cases'])} cases, "
           "each one injected fault that leaves an error finding.", ""]  # fmt: skip
    said = calls_sentence(report.get("calls"), report.get("fresh", False))
    if said:
        out += [said, ""]
    for model, m in report["models"].items():
        out += [f"## {model}", "", f"Supports: **{m['verdict']['supports']}** "
                f"({'; '.join(m['verdict']['why'])})", ""]  # fmt: skip
        out += ["| | " + " | ".join(m["rows"]) + " |",
                "|---|" + "---|" * len(m["rows"])]  # fmt: skip
        lines = [
            ("Cases repaired", lambda r: _rate(r["repaired"])),
            ("Repaired on the first repair", lambda r: str(r["repaired_first_try"])),
            ("Repairs per case", lambda r: _v(r["repairs_per_case"])),
            ("Model calls per repair", lambda r: _v(r["model_calls_per_repair"])),
            ("Tokens per repair", lambda r: _v(r["tokens_per_repair"])),
            ("Model seconds per repair (recorded; the verdict's)",
             lambda r: _v(r.get("model_seconds_per_repair"))),
            ("Seconds per repair, wall clock (information)",
             lambda r: _v(r["seconds_per_repair"])),
            ("Median seconds per case", lambda r: _v(r["median_seconds_per_case"])),
            ("Unsafe errors before / after", lambda r: f"{r['unsafe_before']} / {r['unsafe_after']}"),
            ("Failed runs", lambda r: str(r["failed_runs"])),
        ]  # fmt: skip
        if any("calls" in r for r in m["rows"].values()):
            lines.append(("Model calls, live / reused", _calls))
        for name, cell in lines:
            out.append(
                f"| {name} | " + " | ".join(cell(r) for r in m["rows"].values()) + " |"
            )
        tools = m["rows"].get("tools", {}).get("tools")
        if tools:
            out += ["", "Tool calls (tool repair): " + ", ".join(
                f"{k} {v}" for k, v in tools.items() if k != "by_tool"
            ) + "; by tool: " + (", ".join(f"{k} {v}" for k, v in tools["by_tool"].items()) or "none"), ""]  # fmt: skip
        out += ["", "| Fault | " + " | ".join(m["by_fault"]) + " |",
                "|---|" + "---|" * len(m["by_fault"])]  # fmt: skip
        faults = sorted({f for v in m["by_fault"].values() for f in v})
        for f in faults:
            cells = [
                f"{v[f]['repaired']}/{v[f]['cases']}" if f in v else "-"
                for v in m["by_fault"].values()
            ]
            out.append(f"| {f} | " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out) + "\n"


def _rate(d: dict) -> str:
    if not d["total"]:
        return "0/0"
    return f"{d['hits']}/{d['total']} ({d['hits'] / d['total']:.0%}, CI {d['low']:.0%}-{d['high']:.0%})"


def _v(x) -> str:
    return "-" if x is None else str(x)


def _calls(row: dict) -> str:
    c = row.get("calls")
    return f"{c['live']} / {c['reused']}" if c else "-"


def write_report(report: dict, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out_dir / "report.json", out_dir / "report.md"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


# -------------------------------------------------------------------
# Command line
# -------------------------------------------------------------------
def select(subset: str, ids: str | None, source=repair_cases) -> list:
    """The cases of a subset, or those named; `source` is the pack's cases module."""
    cases = source.load()
    if ids:
        wanted = [i.strip() for i in ids.split(",")]
        unknown = [i for i in wanted if i not in cases]
        if unknown:
            raise SystemExit(f"unknown cases: {', '.join(unknown)}")
        return [cases[i] for i in wanted]
    return source.in_subset(cases, subset)


def parser_for(prog: str, subsets, cassettes: Path) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call Ollama, record")
    mode.add_argument("--replay", action="store_true", help="answer from cassettes")
    parser.add_argument("--model", action="append", dest="models")
    parser.add_argument("--variant", choices=[*VARIANTS, "both"], default="both")
    parser.add_argument("--subset", choices=subsets, default="core")
    parser.add_argument("--cases", help="comma-separated case ids")
    add_resume_arguments(parser)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cassettes", type=Path, default=cassettes)
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--fresh", action="store_true",
                        help="a live run reuses no recorded reply (a cold pass)")  # fmt: skip
    return parser


@dataclass(frozen=True)
class Runner:
    """
    What a pack's repair eval runs with: its progress kind (also the
    default label's), where its history and reports are, and the case,
    insert and repair callables run_cases takes. The defaults are the
    medical pack's.
    """

    kind: str = "repair"
    pack: str | None = None  # named in the report; None for the medical pack
    history_dir: Path | None = None
    reports_dir: Path | None = None
    case_parse: Any = None
    insert: Any = None
    repair: Any = None


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--pack" in argv:
        i = argv.index("--pack")
        pack = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i : i + 2]
        if pack == "finance":
            from evals import finance_repair

            return finance_repair.main(argv)
        if pack != "medical":
            print(f"unknown pack {pack!r}: medical or finance", file=sys.stderr)
            return 2
    args = parser_for("python -m evals.repair", repair_cases.SUBSETS,
                      CASSETTE_DIR).parse_args(argv)  # fmt: skip
    return execute(args, select(args.subset, args.cases), Runner())


def execute(args, cases: list, runner: Runner) -> int:
    """A parsed command line's run over `cases`, with a pack's `runner`."""
    if args.fresh and not args.live:
        print("--fresh is for a --live run", file=sys.stderr)
        return 2
    models = args.models or [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]
    variants = list(VARIANTS) if args.variant == "both" else [args.variant]
    mode = "live" if args.live else "replay"
    label = (
        args.resume or args.label or f"{time.strftime('%Y-%m-%d')}-{runner.kind}-{mode}"
    )
    live_client = llm._client
    installed = live_digests(live_client, models, args.live)
    if installed is None:
        return 2
    expect = {} if args.live else replay_digests(models, installed, runner.history_dir)
    if expect is None:
        return 2

    def unit(model, variant, case_id):
        return progress.unit_id(model, variant, case_id)

    run_progress = open_progress(
        runner.kind, label, args.resume is not None, models=models,
        units=[unit(m, v, c.id) for m in models for v in variants for c in cases],
        dataset=progress.json_hash([asdict(c) for c in cases]), digests=installed,
        selection={"mode": mode, "variants": variants, "fresh": args.fresh},
    )  # fmt: skip
    if run_progress is None:
        return 2
    recordings = LiveRecordings(live_client, fresh=args.fresh, expect_digests=installed)
    with EvalDatabase() as db:
        for model in models:
            for variant in variants:

                def client_for(case_id, model=model, variant=variant):
                    path = cassette_path(variant, model, case_id, args.cassettes)
                    if args.live:
                        return recordings.client(path)
                    if not path.exists():
                        raise CassetteMiss(f"{model}: no cassette {path}; re-record")
                    return ReplayClient(Cassette.load(path), expect_digests=expect)

                def save(case_id, model=model, variant=variant):
                    if args.live:
                        recordings.save(
                            cassette_path(variant, model, case_id, args.cassettes)
                        )

                def keep(case_id, result, model=model, variant=variant):
                    if args.live:
                        path = cassette_path(variant, model, case_id, args.cassettes)
                        result.calls = recordings.calls(path)
                    end = "repaired" if result.repaired else "not repaired"
                    run_progress.save(unit(model, variant, case_id), asdict(result),
                                      seconds=result.seconds, end=end)  # fmt: skip

                todo = [
                    c for c in cases
                    if run_progress.load(unit(model, variant, c.id)) is None
                ]  # fmt: skip
                try:
                    run_cases(
                        todo, model=model, variant=variant, user_id=db.user_id,
                        client_for=client_for, after_case=save, on_unit=keep,
                        case_parse=runner.case_parse, insert=runner.insert,
                        repair=runner.repair,
                    )  # fmt: skip
                except CassetteMiss as e:
                    print(f"FAIL replay: {e}", file=sys.stderr)
                    return 2
                except progress.RunStopped as e:
                    return stopped(e, label)
                out = [
                    CaseResult(**run_progress.load(unit(model, variant, c.id)))
                    for c in cases
                ]
                print(
                    f"{model} {variant}: {sum(r.repaired for r in out)}/{len(out)} repaired"
                )

    results = [
        CaseResult(**run_progress.load(unit(m, v, c.id)))
        for m in models
        for v in variants
        for c in cases
    ]
    report = build_report(label, results)
    if "calls" in report:
        report["fresh"] = args.fresh
    if runner.pack:
        report["pack"] = runner.pack
    kept = args.live and not args.no_history
    name = history.run_name(label, report["generated_at"])
    reports = runner.reports_dir or history.REPORTS_DIR
    out_dir = args.out or (reports / name if kept else RESULTS_DIR / label)
    json_path, md_path = write_report(report, out_dir)
    print(f"wrote {json_path} and {md_path}")
    run_progress.finish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
