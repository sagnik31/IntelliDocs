"""
The finance pack's overview eval: a folder summary's few sentences, written
by each model from facts that code computed from the answer keys, so a
reading or parsing error never reaches them. The same shape as the patient
overview eval (evals/overview.py).

    python -m evals.overview --pack finance --live   [--model M ...] [--folders a,b]
                                                     [--fresh]
                                                     [--label NAME | --resume NAME]
    python -m evals.overview --pack finance --replay [same options]

Each folder of the dataset is one unit per model: its invoices with their
answer keys as the records and the manifest's expected end state as their
status, made into facts (domains/finance/summary/facts.py) and given to the
model as the service does (summary/overview.py), retry and check included.

Code scores each overview: whether it was **shown** (passed the check),
the attempts, what the check found unknown (counts only), and whether a
shown overview names the vendor with the largest total and gives the total
of every invoice total. A live run records each unit's replies under
scripts/evals/finance/cassettes/overview/<model>/ and resumes like the
other evals. It answers a request byte-identical to one the previous live
run recorded for that unit, with the same model build, from the recording,
and counts its calls live and reused; --fresh reuses nothing. With no
cassettes, --replay says so and exits 0. Reports go to
scripts/evals/results/<label>/ (not committed). See docs/finance.md.
"""

import argparse
import json
import statistics
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import llm
from dataset.invoices import DATASET_DIR
from domains.finance.summary.build import OVERVIEW_PROMPT_FILE
from domains.finance.summary.facts import Facts, SummaryInput, build_facts, money
from domains.finance.summary.overview import write_overview
from evals import progress
from evals.cassettes import (
    Cassette,
    CassetteMiss,
    LiveRecordings,
    ReplayClient,
    calls_sentence,
    total_calls,
)
from evals.finance_faultcheck import answer_key, documents, manifest
from evals.overview import as_primary
from evals.run import (
    RESULTS_DIR,
    add_resume_arguments,
    cassette_path,
    live_digests,
    open_progress,
    replay_digests,
    stopped,
)
from evals.stats import wilson

STAGE = "overview"
CASSETTE_DIR = DATASET_DIR.parent / "cassettes"
HISTORY_DIR = DATASET_DIR.parent / "history"
FIRST_UPLOAD = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


def folders(dataset_dir: Path = DATASET_DIR) -> list[str]:
    """The dataset's folders that hold at least one invoice, in order."""
    held = {d["folder"] for d in documents(dataset_dir).values()}
    return [f["key"] for f in manifest(dataset_dir)["folders"] if f["key"] in held]


def folder_inputs(folder: str, dataset_dir: Path = DATASET_DIR) -> list[SummaryInput]:
    """The folder's invoices as the summary job would load them, in id order."""
    entries = documents(dataset_dir)
    ids = sorted(d for d, e in entries.items() if e["folder"] == folder)
    return [
        SummaryInput(
            document_id=f"doc-{doc_id}",
            name=entries[doc_id]["file"].split("/")[-1],
            uploaded_at=FIRST_UPLOAD + timedelta(days=n),
            status=entries[doc_id]["expected_end_state"],
            record=answer_key(doc_id, dataset_dir),
        )
        for n, doc_id in enumerate(ids)
    ]


def folder_facts(folder: str, dataset_dir: Path = DATASET_DIR) -> Facts:
    return build_facts(folder_inputs(folder, dataset_dir))


def _normal(text: str) -> str:
    return text.replace(",", "")


def run_one(folder: str, prompt: str, dataset_dir: Path = DATASET_DIR) -> dict:
    """One folder's overview, written and checked; what its unit keeps."""
    import model_health

    model_health.reset()
    llm._digests.clear()
    facts = folder_facts(folder, dataset_dir)
    start = time.monotonic()
    overview = write_overview(facts, prompt)
    seconds = time.monotonic() - start
    if overview.outcome == "no_model":
        raise progress.RunStopped("no model answered the overview")
    text = _normal(overview.text or "")
    top = facts.by_vendor[0] if facts.by_vendor else None
    check = overview.check
    return {
        "folder": folder,
        "outcome": overview.outcome,
        "text": overview.text,
        "attempts": overview.attempts,
        "unknown_numbers": check.unknown_numbers if check else 0,
        "unknown_words": check.unknown_words if check else 0,
        "names_top_vendor": bool(top and top.label.casefold() in text.casefold()),
        "gives_total": bool(
            facts.total.amounts
            and money(facts.total.total).rstrip("0").rstrip(".") in text
        ),
        "seconds": seconds,
    }


def model_row(units: list[dict]) -> dict:
    n = len(units)
    shown = [u for u in units if u["outcome"] == "shown"]
    times = [u["seconds"] for u in units if u.get("seconds") is not None]
    row = {
        "overviews": n,
        "shown": wilson(len(shown), n).as_dict(),
        "rejected": sum(u["outcome"] == "rejected" for u in units),
        "empty": sum(u["outcome"] == "empty" for u in units),
        "attempts": sum(u["attempts"] for u in units),
        "names_top_vendor": sum(u["names_top_vendor"] for u in shown),
        "gives_total": sum(u["gives_total"] for u in shown),
        "seconds_per_overview": statistics.median(times) if times else None,
        "units": units,
    }
    calls = total_calls(u.get("calls") for u in units)
    if calls is not None:
        row["calls"] = calls
    return row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.overview --pack finance")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call the model, record")
    mode.add_argument("--replay", action="store_true", help="answer from cassettes")
    parser.add_argument("--model", action="append", dest="models")
    parser.add_argument("--folders", help="comma-separated folder keys")
    parser.add_argument("--cassettes", type=Path, default=CASSETTE_DIR)
    parser.add_argument("--out", type=Path)
    add_resume_arguments(parser)
    parser.add_argument("--fresh", action="store_true",
                        help="a live run reuses no recorded reply (a cold pass)")  # fmt: skip
    args = parser.parse_args(argv)
    if args.fresh and not args.live:
        parser.error("--fresh is for a --live run")

    every = folders()
    chosen = every if not args.folders else [f.strip() for f in args.folders.split(",")]
    unknown = [f for f in chosen if f not in every]
    if unknown:
        raise SystemExit(f"unknown folders: {', '.join(unknown)}")
    recorded = args.cassettes / STAGE
    if args.replay and not (recorded.exists() and any(recorded.rglob("*.json"))):
        print(
            "finance overview: no cassettes yet. No model has written a folder "
            f"overview ({recorded}); a live run records the replies."
        )
        return 0
    models = args.models or [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]
    run_mode = "live" if args.live else "replay"
    label = (
        args.resume
        or args.label
        or f"{time.strftime('%Y-%m-%d')}-finance-{run_mode}-overview"
    )
    live_client = llm._client
    installed = live_digests(live_client, models, args.live)
    if installed is None:
        return 2
    expect = {} if args.live else replay_digests(models, installed, HISTORY_DIR)
    if expect is None:
        return 2
    run_progress = open_progress(
        "finance-overview", label, args.resume is not None, models=models,
        units=[progress.unit_id(m, f) for m in models for f in chosen],
        dataset=progress.json_hash(manifest()), digests=installed,
        selection={"mode": run_mode, "fresh": args.fresh},
    )  # fmt: skip
    if run_progress is None:
        return 2
    recordings = LiveRecordings(live_client, fresh=args.fresh, expect_digests=installed)
    prompt = OVERVIEW_PROMPT_FILE.read_text(encoding="utf-8")
    for model in models:
        for folder in chosen:
            unit = progress.unit_id(model, folder)
            if run_progress.load(unit) is not None:
                continue
            path = cassette_path(model, folder, args.cassettes, STAGE)
            with as_primary(model):
                if args.live:
                    llm._client = recordings.client(path)
                elif path.exists():
                    llm._client = ReplayClient(
                        Cassette.load(path), expect_digests=expect
                    )
                else:
                    print(f"FAIL replay: {model}: no cassette {path}; re-record",
                          file=sys.stderr)  # fmt: skip
                    return 2
                try:
                    data = run_one(folder, prompt)
                except CassetteMiss as e:
                    print(f"FAIL replay: {e}", file=sys.stderr)
                    return 2
                except progress.RunStopped as e:
                    return stopped(e, label)
            if args.live:
                recordings.save(path)
                data = {**data, "calls": recordings.calls(path)}
            run_progress.save(unit, data, seconds=data["seconds"], end=data["outcome"])
        print(f"{model}: {len(chosen)} folders")

    report = {
        "eval": "overview",
        "pack": "finance",
        "label": label,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dataset": manifest().get("name"),
        "models": {
            m: model_row([run_progress.load(progress.unit_id(m, f)) for f in chosen])
            for m in models
        },
    }
    calls = total_calls(row.get("calls") for row in report["models"].values())
    if calls is not None:
        report["calls"] = calls
        report["fresh"] = args.fresh
    for m, row in report["models"].items():
        s = row["shown"]
        print(
            f"{m}: shown {s['hits']}/{s['total']}, names the largest vendor "
            f"{row['names_top_vendor']}, gives the total {row['gives_total']}"
        )
    said = calls_sentence(report.get("calls"), args.fresh)
    if said:
        print(said)
    out_dir = args.out or RESULTS_DIR / label
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"wrote {out_dir / 'report.json'}")
    run_progress.finish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
