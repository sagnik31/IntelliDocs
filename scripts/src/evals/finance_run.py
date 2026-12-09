"""
The finance pack's end-to-end eval: every synthetic invoice and receipt
through the real document graph, as the app reads it, scored against its
answer key, for each model as the primary.

    python -m evals.run --pack finance --live   [--stage S] [--model M ...]
                                                [--docs i01,i02] [--split dev]
    python -m evals.run --pack finance --replay [same options] [--known-stale]

It is the medical runner (evals/run.py) with the finance pack's dataset
(scripts/evals/finance/dataset/), its scoring (evals/finance_score.py) and
its own recordings, history and reports, so neither pack's results mix
with the other's:

- cassettes in scripts/evals/finance/cassettes/<model>/<doc>.json (the
  vision and reasoning stages under vision/ and reasoning/), recorded by
  --live and answered by --replay exactly as the medical ones are
  (evals/cassettes.py);
- a live run's report in scripts/evals/finance/reports/<name>/ and its
  entry, which names the pack, in scripts/evals/finance/history/; a replay's
  report in scripts/evals/results/<label>/ (gitignored);
- stale recordings in scripts/evals/finance/stale_recordings.json, when
  there are any (evals/stale.py).

Each dataset folder is a case of the finance pack in the eval database, and
its documents are uploaded to it in id order. A document's first state is
the worker's (document_jobs.document_state), so the duplicate check sees
the folder's documents read before it, as in the app. A run saves its
progress after each document and resumes with --resume, as the medical
runner does (evals/progress.py).

With no cassettes recorded yet, --replay says so and exits 0: recording
them is a live run, which waits for the owner. See docs/finance.md.
"""

import argparse
import sys
import time
from pathlib import Path

import psycopg

import document_jobs
from observability.decisions import UNDECIDED
import llm
import settings
from dataset.invoices import DATASET_DIR
from evals import finance_score, history, progress, run, stale
from evals.cassettes import Cassette, CassetteMiss, RecordingClient, ReplayClient
from evals.cassettes import ReusingClient
from evals.finance_faultcheck import answer_key, documents, manifest
from evals.keys import with_text_layers
from evals.report import DocumentResult, ModelRun
from evals.transcription import score_transcription
from domains.finance.record import InvoiceRecord
from domains.finance.validators import printed_values
from domains.medical.validators.fields import CitedField
from pipeline import graph
from record.pages import PageTranscription

PACK = "finance"
FINANCE_DIR = DATASET_DIR.parent
CASSETTE_DIR = FINANCE_DIR / "cassettes"
HISTORY_DIR = FINANCE_DIR / "history"
REPORTS_DIR = FINANCE_DIR / "reports"
STALE_FILE = FINANCE_DIR / "stale_recordings.json"
RESULTS_DIR = run.RESULTS_DIR
REPORT_VERSION = 1


# -------------------------------------------------------------------
# One document
# -------------------------------------------------------------------
def folder_case(
    conn, user_id: str, folder: str, dataset_dir: Path = DATASET_DIR
) -> str:
    """The eval account's case for a dataset folder, made on first use."""
    name = next(
        f["name"] for f in manifest(dataset_dir)["folders"] if f["key"] == folder
    )
    with conn.cursor() as cur:
        cur.execute(
            "SELECT c.id FROM cases c JOIN staff_users u ON u.org_id = c.org_id"
            " WHERE u.id = %s AND c.domain = %s AND c.name = %s"
            " AND c.deleted_at IS NULL",
            (user_id, PACK, name),
        )
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO cases (org_id, domain, name, created_by)"
                " SELECT org_id, %s, %s, id FROM staff_users WHERE id = %s"
                " RETURNING id",
                (PACK, name, user_id),
            )
            row = cur.fetchone()
        return str(row[0])


def insert_document(
    conn, user_id: str, doc_id: str, dataset_dir: Path = DATASET_DIR
) -> str:
    """A documents row for a dataset document in its folder's case; its id."""
    entry = documents(dataset_dir)[doc_id]
    case_id = folder_case(conn, user_id, entry["folder"], dataset_dir)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO documents (case_id, uploaded_by, original_name,"
            " content_type, storage_path) VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (case_id, user_id, entry["file"].split("/")[-1], entry["content_type"],
             str(dataset_dir / entry["file"])),
        )  # fmt: skip
        return str(cur.fetchone()[0])


def run_one(
    doc_id: str, user_id: str, dataset_dir: Path = DATASET_DIR, stage: str = "e2e"
):
    """One document through the stage's graph, from the worker's first state."""
    with psycopg.connect(settings.database_url(), autocommit=True) as conn:
        document_id = insert_document(conn, user_id, doc_id, dataset_dir)
        state = document_jobs.document_state(conn, document_id)
    # The domain is left to the route step; the folder's other documents
    # are still given to the pack's checks.
    state["domain"] = UNDECIDED
    if stage == "reasoning":
        key = answer_key(doc_id, dataset_dir)
        state["transcriptions"] = with_text_layers(doc_id, key.pages, dataset_dir)
    options, version = run.GRAPHS[stage]
    return graph.run_document(
        state,
        graph=graph.build(**options),
        graph_version=version,
        end_state="needs_review" if stage == "vision" else None,
    )


def cited_fields(record: InvoiceRecord) -> list[CitedField]:
    """Every printed value with its citation, for the transcription score."""
    return [CitedField(i, f, t, c) for i, f, c, t in printed_values(record)]


def scores_of(
    doc_id: str,
    record: InvoiceRecord | None,
    pages: list[PageTranscription] | None,
    stage: str,
    dataset_dir: Path = DATASET_DIR,
):
    """A document's record and transcription scores for its stage."""
    key = answer_key(doc_id, dataset_dir)
    rec = None if stage == "vision" else finance_score.score_record(record, key)
    trans = (
        None
        if stage == "reasoning"
        else score_transcription(pages, key, fields=cited_fields(key))
    )
    return rec, trans


def result_of(
    doc_id: str, data: dict, dataset_dir: Path = DATASET_DIR, stage: str = "e2e"
) -> tuple[DocumentResult, run.Outcome]:
    """A document's result and outcome from its progress file."""
    record = InvoiceRecord.model_validate(data["record"]) if data["record"] else None
    if record is not None:
        pages = record.pages or None
    elif data.get("pages"):
        pages = [PageTranscription.model_validate(p) for p in data["pages"]]
    else:
        pages = None
    rec, trans = scores_of(doc_id, record, pages, stage, dataset_dir)
    result = DocumentResult(doc_id, rec, trans, data["seconds"], data.get("calls"))
    return result, run.Outcome(**data["outcome"])


# -------------------------------------------------------------------
# The report
# -------------------------------------------------------------------
def expectations(doc_ids: list[str], dataset_dir: Path = DATASET_DIR) -> dict:
    """Each document's expected end state and signals, read in this order."""
    entries, out, read = documents(dataset_dir), {}, {}
    for doc_id in sorted(doc_ids):
        entry = entries[doc_id]
        key = answer_key(doc_id, dataset_dir)
        earlier = read.setdefault(entry["folder"], [])
        out[doc_id] = finance_score.expected_outcome(entry, key, earlier)
        earlier.append(key)
    return out


def build_report(
    label: str,
    runs: list[ModelRun],
    outcomes: dict[str, dict[str, run.Outcome]],
    *,
    stage: str,
    dataset_dir: Path = DATASET_DIR,
) -> dict:
    """The report as data: per model, its summary and every document's row."""
    models = {}
    for r in runs:
        ids = [d.document_id for d in r.documents]
        expect = expectations(ids, dataset_dir)
        rows, docs = [], []
        for d in r.documents:
            out = outcomes[r.model][d.document_id]
            end, signals = expect[d.document_id]
            rows.append({"score": d.record, "end": out.end_state,
                         "signals": out.signals, "expected_end": end,
                         "expected_signals": signals})  # fmt: skip
            docs.append({
                "id": d.document_id,
                "split": documents(dataset_dir)[d.document_id]["split"],
                "seconds": d.seconds,
                "calls": d.calls,
                "end_state": out.end_state,
                "expected_end_state": end,
                "signals": out.signals,
                "expected_signals": signals,
                "record_model_role": out.record_model_role,
                "error": out.error,
                "record": d.record.as_dict() if d.record is not None else None,
                "transcription": _transcription(d.transcription),
            })  # fmt: skip
        summary = (
            finance_score.summarise(rows)
            if stage != "vision"
            else {"documents": len(rows)}
        )
        times = [d.seconds for d in r.documents if d.seconds is not None]
        models[r.model] = {
            "summary": summary,
            "transcription": _transcription_total(r.documents),
            "seconds_per_document": r.seconds_per_document,
            "seconds_total": sum(times) if times else None,
            "calls": _calls(r.documents),
            "documents": docs,
        }
    return {
        "report_version": REPORT_VERSION,
        "pack": PACK,
        "label": label,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "stage": stage,
        "dataset": manifest(dataset_dir)["name"],
        "models": models,
    }


def _transcription(t) -> dict | None:
    if t is None:
        return None
    return {
        "pages_expected": t.pages_expected,
        "pages_got": t.pages_got,
        "char_edits": t.char_edits,
        "chars_expected": t.chars_expected,
        "values": t.values.as_dict(),
        "missing_values": [
            {"item_id": m.item_id, "field": m.field, "page": m.page}
            for m in t.missing_values
        ],
    }


def _transcription_total(docs: list[DocumentResult]) -> dict | None:
    scored = [d.transcription for d in docs if d.transcription is not None]
    if not scored:
        return None
    edits = sum(t.char_edits for t in scored)
    chars = sum(t.chars_expected for t in scored)
    found = sum(t.values.correct for t in scored)
    total = sum(t.values.total for t in scored)
    return {
        "documents": len(scored),
        "cer": edits / chars if chars else None,
        "values": {"hits": found, "total": total},
    }


def _calls(docs: list[DocumentResult]) -> dict | None:
    calls = [d.calls for d in docs if d.calls]
    if not calls:
        return None
    return {k: sum(c[k] for c in calls) for k in ("live", "reused")}


def _pct(t: dict | None) -> str:
    if not t or not t.get("total"):
        return "-"
    return f"{t['hits']}/{t['total']} ({100 * t['hits'] / t['total']:.1f}%)"


def render_markdown(report: dict) -> str:
    lines = [f"# Finance eval: {report['label']}", "",
             f"Stage {report['stage']}, dataset {report['dataset']}, "
             f"generated {report['generated_at']}.", ""]  # fmt: skip
    for name, m in report["models"].items():
        s, t = m["summary"], m["transcription"]
        lines += [f"## {name}", ""]
        if "classification" in s:
            lines += [
                f"- Documents: {s['documents']}",
                f"- Classified correctly: {_pct(s['classification'])}",
                f"- Printed values read correctly: {_pct(s['fields'])}"
                f" ({s['fields_extra']} read that the key doesn't hold)",
                f"- Routed where expected: {_pct(s['routing'])}",
                f"- Expected signals raised: {_pct(s['expected_signals_raised'])}",
                f"- Clean documents sent to review: {s['clean_flagged']}",
            ]
        if t:
            cer = "-" if t["cer"] is None else f"{100 * t['cer']:.2f}%"
            lines += [f"- Transcription: character error rate {cer}, "
                      f"values found {_pct(t['values'])}"]  # fmt: skip
        lines += ["", "| Document | End | Expected | Signals | Expected signals | Fields |",
                  "|---|---|---|---|---|---|"]  # fmt: skip
        for d in m["documents"]:
            rec = d["record"]
            fields = f"{rec['fields_correct']}/{rec['fields_expected']}" if rec else "-"
            lines.append(
                f"| {d['id']} | {d['end_state']} | {d['expected_end_state']} | "
                f"{', '.join(d['signals']) or '-'} | "
                f"{', '.join(d['expected_signals']) or '-'} | {fields} |"
            )
        lines.append("")
    return "\n".join(lines)


def write_report(report: dict, out_dir: Path) -> tuple[Path, Path]:
    import json

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out_dir / "report.json", out_dir / "report.md"
    json_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def history_entry(report: dict, *, digests: dict, report_path: str | None) -> dict:
    """The run's small committed entry: what made it, and its counts."""
    return {
        "history_version": history.HISTORY_VERSION,
        "pack": PACK,
        "label": report["label"],
        "generated_at": report["generated_at"],
        "mode": "live",
        "stage": report["stage"],
        "dataset": report["dataset"],
        "code": history.code(),
        "prompts": history.prompt_hashes(),
        "digests": dict(sorted(digests.items())),
        "generation_options": dict(llm.GENERATION_OPTIONS),
        "report": report_path,
        "calls": {n: m["calls"] for n, m in report["models"].items()},
        "documents": {
            n: [d["id"] for d in m["documents"]] for n, m in report["models"].items()
        },
        "models": {
            n: {"summary": m["summary"], "transcription": m["transcription"]}
            for n, m in report["models"].items()
        },
    }


# -------------------------------------------------------------------
# Command line
# -------------------------------------------------------------------
def recorded(root: Path, ids=None) -> list[Path]:
    """The cassettes under `root`; with `ids`, only those of these documents
    (the other finance evals record into folders under the same root)."""
    found = sorted(root.rglob("*.json")) if root.exists() else []
    return found if ids is None else [p for p in found if p.stem in ids]


def select(docs: str | None, split: str | None, dataset_dir: Path = DATASET_DIR):
    entries = documents(dataset_dir)
    ids = sorted(entries) if not docs else [d.strip() for d in docs.split(",")]
    unknown = [d for d in ids if d not in entries]
    if unknown:
        raise SystemExit(f"unknown documents: {', '.join(unknown)}")
    # In id order whatever order they were named in: the duplicate check
    # compares each document with the folder's documents read before it.
    return sorted(d for d in ids if split is None or entries[d]["split"] == split)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run --pack finance")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--live", action="store_true", help="call Ollama, record")
    mode.add_argument("--replay", action="store_true", help="answer from cassettes")
    parser.add_argument("--stage", choices=run.STAGES, default="e2e")
    parser.add_argument("--model", action="append", dest="models")
    parser.add_argument("--docs", help="comma-separated ids, e.g. i01,i07")
    parser.add_argument("--split", choices=["dev", "test"])
    run.add_resume_arguments(parser)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--cassettes", type=Path, default=CASSETTE_DIR)
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--fresh", action="store_true",
                        help="a live run reuses no recorded reply (a cold pass)")  # fmt: skip
    parser.add_argument("--known-stale", action="store_true",
                        help="a replay leaves out the listed stale recordings")  # fmt: skip
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    stage = args.stage
    if args.known_stale and (args.live or stage != "e2e"):
        parser.error("--known-stale is for an end-to-end --replay")
    if args.fresh and not args.live:
        parser.error("--fresh is for a --live run")
    if args.replay and not recorded(args.cassettes, documents()):
        print(
            "finance: no cassettes yet. The finance dataset has no recorded "
            f"model replies ({args.cassettes}); a live run records them."
        )
        return 0

    models = args.models or [llm.PRIMARY_MODEL, llm.FALLBACK_MODEL]
    doc_ids = select(args.docs, args.split)
    mode_name = "live" if args.live else "replay"
    default = f"{time.strftime('%Y-%m-%d')}-finance-{mode_name}"
    if stage != "e2e":
        default += f"-{stage}"
    label = args.resume or args.label or default
    live_client = llm._client
    installed = run.live_digests(live_client, models, args.live)
    if installed is None:
        return 2
    expect = {} if args.live else run.replay_digests(models, installed, HISTORY_DIR)
    if expect is None:
        return 2
    listed = stale.load("e2e", STALE_FILE) if args.known_stale else {}
    skipped = {m: [d for d in doc_ids if d in listed.get(m, ())] for m in models}
    measured = {m: stale.without(doc_ids, listed, m) for m in models}
    units = [progress.unit_id(m, d) for m in models for d in measured[m]]
    run_progress = run.open_progress(
        "finance-run", label, args.resume is not None, models=models, units=units,
        dataset=progress.json_hash(manifest()),
        digests=installed,
        selection={"mode": mode_name, "split": args.split, "stage": stage,
                   "fresh": args.fresh, "cassettes": str(args.cassettes.resolve())},
    )  # fmt: skip
    if run_progress is None:
        return 2
    with run.EvalDatabase() as db:
        for model in models:
            cassettes: dict[str, Cassette] = {}
            reused: dict[str, ReusingClient] = {}

            def client_for(doc_id, model=model, cassettes=cassettes, reused=reused):
                path = run.cassette_path(model, doc_id, args.cassettes, stage)
                if args.live:
                    cassettes[doc_id] = Cassette()
                    recording = RecordingClient(live_client, cassettes[doc_id])
                    earlier = None
                    if not args.fresh:
                        earlier = run.earlier_cassette(
                            model, doc_id, args.cassettes, stage
                        )
                    if earlier is None:
                        return recording
                    reused[doc_id] = ReusingClient(
                        earlier, recording, expect_digests=installed
                    )
                    return reused[doc_id]
                if not path.exists():
                    raise CassetteMiss(f"{model}: no cassette {path}; re-record")
                return ReplayClient(Cassette.load(path), expect_digests=expect)

            def save(doc_id, model=model, cassettes=cassettes):
                if args.live:
                    path = run.cassette_path(model, doc_id, args.cassettes, stage)
                    cassettes[doc_id].save(path)

            def earlier(doc_id, reused=reused) -> float:
                return reused[doc_id].reused_seconds if doc_id in reused else 0.0

            def keep(doc_id, final, outcome, seconds, model=model,
                     cassettes=cassettes, reused=reused):  # fmt: skip
                digests = cassettes[doc_id].digests() if doc_id in cassettes else {}
                n = reused[doc_id].reused if doc_id in reused else 0
                made = len(cassettes[doc_id].entries) if doc_id in cassettes else 0
                calls = {"live": made - n, "reused": n} if args.live else None
                run_progress.save(
                    progress.unit_id(model, doc_id),
                    run.unit_data(
                        final, outcome, seconds, digests=digests, calls=calls
                    ),
                    seconds=seconds,
                    end=outcome.end_state,
                )

            todo = [
                d for d in measured[model]
                if run_progress.load(progress.unit_id(model, d)) is None
            ]  # fmt: skip
            # A resumed run reads again the documents it already finished, so
            # the duplicate check sees them as the uninterrupted run did.
            done = [d for d in measured[model] if d not in todo]
            try:
                _reload(db, done, model, run_progress)
                run.run_model(
                    model, todo, user_id=db.user_id, client_for=client_for,
                    after_document=save, on_unit=keep, stage=stage,
                    extra_seconds=earlier, run_doc=run_one,
                    dataset_dir=DATASET_DIR, scores=scores_of,
                )  # fmt: skip
                fresh = stale.replaying(
                    skipped[model],
                    lambda d, model=model, client_for=client_for: run.run_model(
                        model, [d], user_id=db.user_id, client_for=client_for,
                        run_doc=run_one,
                    dataset_dir=DATASET_DIR, scores=scores_of,
                    ),
                )  # fmt: skip
            except CassetteMiss as e:
                print(f"FAIL replay: {e}", file=sys.stderr)
                return 2
            except progress.RunStopped as e:
                return run.stopped(e, label)
            if fresh:
                print(
                    f"FAIL replay: {model}: {', '.join(fresh)} replay again; take "
                    f"them off {STALE_FILE.name}",
                    file=sys.stderr,
                )
                return 2
            _clear(db)
            print(f"{model}: {len(measured[model])} documents")

    runs, outcomes, digests = [], {}, {}
    for model in models:
        r, out = ModelRun(model), {}
        for doc_id in measured[model]:
            data = run_progress.load(progress.unit_id(model, doc_id))
            result, out[doc_id] = result_of(doc_id, data, stage=stage)
            r.documents.append(result)
            digests.update(data.get("digests") or {})
        runs.append(r)
        outcomes[model] = out
    report = build_report(label, runs, outcomes, stage=stage)
    report["fresh"] = bool(args.live and args.fresh)
    if any(skipped.values()):
        report["not_measured"] = skipped
        print(stale.notice("e2e", skipped))
    kept = args.live and not args.no_history
    name = history.run_name(label, report["generated_at"])
    out_dir = args.out or (REPORTS_DIR / name if kept else RESULTS_DIR / label)
    json_path, md_path = write_report(report, out_dir)
    print(f"wrote {json_path} and {md_path}")
    if kept:
        entry = history_entry(report, digests=digests, report_path=_relative(out_dir))
        print(f"history: {history.write_entry(entry, HISTORY_DIR)}")
    run_progress.finish()
    return 0


def _reload(db, doc_ids: list[str], model: str, run_progress) -> None:
    """Store the finished documents' records again in the fresh database, so
    the documents after them are checked against them as before."""
    if not doc_ids:
        return
    with psycopg.connect(db.url, autocommit=True) as conn:
        for doc_id in doc_ids:
            data = run_progress.load(progress.unit_id(model, doc_id))
            document_id = insert_document(conn, db.user_id, doc_id)
            if data["record"] is None:
                continue
            record = InvoiceRecord.model_validate(data["record"])
            record = record.model_copy(
                update={"document": record.document.model_copy(
                    update={"document_id": document_id})}
            )  # fmt: skip
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO document_records (document_id, schema_version, record)"
                    " VALUES (%s, %s, %s)",
                    (document_id, record.schema_version,
                     psycopg.types.json.Jsonb(record.model_dump(mode="json"))),
                )  # fmt: skip


def _clear(db) -> None:
    """Delete the model's folders, so the next model's run starts empty."""
    with psycopg.connect(db.url, autocommit=True) as conn:
        conn.execute("DELETE FROM cases WHERE domain = %s", (PACK,))


def _relative(path: Path) -> str | None:
    try:
        return path.resolve().relative_to(FINANCE_DIR.resolve()).as_posix()
    except ValueError:
        return None


if __name__ == "__main__":
    sys.exit(main())
