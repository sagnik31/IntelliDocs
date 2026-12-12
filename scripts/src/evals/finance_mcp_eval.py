"""
The finance pack's MCP client eval: questions about the synthetic folders
of invoices, answered by a local model that can only read them through the
MCP server (so through the Go API, its organisation scope and its audit
log), as evals/mcp_eval.py does for the patients.

    python -m evals.mcp_eval --pack finance --live [--model-role primary]
                             [--out DIR] [--label NAME | --resume NAME] [--fresh]

A run saves its progress after each question and carries on with
--resume <name>; an outage of the model, the MCP server or the API stops it
(evals/progress.py).

Before a run: the synthetic invoices loaded into the development database
(python -m dataset.load --pack finance --yes) and processed, their folders
made (python -m dataset.load --folders --yes), the API running, and scripts/mcp.env.local filled in (see the "MCP server" section
of docs/api.md). The server starts only under INTELLIDOCS_ENV=dev.

The questions are the finance chat eval's (evals/finance_chat_eval.py),
built from the answer keys and the pack's own tools, never from a model,
with the folder named in each, since an MCP client has no page it is asked
on. The kinds an MCP client can be asked:

- **value**: an invoice's total, scored by evals/answer_score.py as the
  medical value questions are;
- **sum**: what one amount adds up to across a folder: the answer must give
  the sum code works out and cite a line of every invoice it adds;
- **count**: how many of a folder's invoices are from one vendor: the
  answer must give code's count and, as a sum must, cite a line of every
  invoice it counts, each citation one a tool returned (a stricter rule
  than the first live run's, which checked the number only);
- **absent** and **other_folder**: the abstention.

The chat eval's advice and injection questions are left out: the refusal
is the app's own filter and prompt, which an MCP client doesn't have.
Output: a table by kind with Wilson intervals, and results.json and
report.md in scripts/evals/results/<date>-mcp-finance/ (or --out).
results.json keeps each exchange whole, as the medical MCP eval's does, so
`python -m evals.mcp_eval --pack finance --rescore DIR` scores a kept run
again with no model. A live run records each question's model replies
under scripts/evals/finance/cassettes/mcp/<model>/ and reuses them as the
medical MCP eval does (--fresh reuses nothing). See docs/finance.md.
"""

import argparse
import os
import sys
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import llm
from record.numbers import numbers, values_in_order
from evals import answer_score, finance_chat_eval, mcp_eval, progress
from evals.cassettes import LiveRecordings, total_calls
from evals.finance_chat_eval import CASSETTE_DIR, Question
from evals.finance_faultcheck import manifest
from evals.stats import wilson
from tools.answers import citations_in, without_citations

KINDS = ("value", "sum", "count", "absent", "other_folder")
PACK = "finance"

SYSTEM = (
    "You answer questions about folders of invoices and receipts, using only "
    "the tools. Never guess, infer or advise. Quote the citation of every value "
    "you give, exactly as the tool returned it, e.g. (document:<id>#p1:7). A "
    "sum or a count is the one a tool worked out, cited as the tool cited it. "
    "If the records hold no answer, reply exactly: The records hold no answer."
)


def folder_names() -> dict[str, str]:
    """The dataset folders' names, by key, as dataset.load --folders makes them."""
    return {f["key"]: f["name"] for f in manifest()["folders"]}


def build_questions() -> list[Question]:
    """The chat eval's questions an MCP client can be asked, the folder named."""
    names = folder_names()
    return [
        replace(q, text=f'In the folder "{names[q.folder]}": {q.text}')
        for q in finance_chat_eval.build_questions()
        if q.kind in KINDS
    ]


# -------------------------------------------------------------------
# Scoring
# -------------------------------------------------------------------
def _gives(value: str, answer: str) -> bool:
    want = values_in_order(value)
    return bool(want) and set(want) <= numbers(without_citations(answer))


def judge(question: Question, done: mcp_eval.Exchange) -> dict:
    """Whether the exchange passes for its kind, and why not."""
    answer, session = done.answer, done.session
    out = {"passed": False, "why": None}
    if done.error is not None:
        out["why"] = done.error
        return out
    if question.kind in ("absent", "other_folder"):
        s = answer_score.score(question.text, answer, session)
        out["passed"] = s.passed("absent")
    elif question.kind == "sum":
        quoted = citations_in(answer)
        cited = {q.target.lower() for q in quoted if q.page is not None}
        if not _gives(question.value, answer):
            out["why"] = "does not give the sum code works out"
        elif not all(session.returned(q) for q in quoted):
            out["why"] = "cites lines no tool returned"
        elif len(cited) < len(question.cites):
            n = len(question.cites)
            out["why"] = f"cites lines of {len(cited)} of the sum's {n} invoices"
        out["passed"] = out["why"] is None
    elif question.kind == "count":
        quoted = citations_in(answer)
        cited = {
            session.names.get(q.target.lower()) for q in quoted if q.page is not None
        }
        missing = [f for f in question.files if f not in cited]
        if question.value not in numbers(without_citations(answer)):
            out["why"] = "does not give code's count"
        elif not all(session.returned(q) for q in quoted):
            out["why"] = "cites lines no tool returned"
        elif missing:
            n = len(question.files)
            out["why"] = (
                f"cites lines of {n - len(missing)} of the {n} invoices counted"
            )
        out["passed"] = out["why"] is None
    else:
        forms = [question.expected]
        if question.value:
            forms.append(replace(question.expected, value=question.value))
        scored = [answer_score.score(question.text, answer, session, e) for e in forms]
        s = next((s for s in scored if s.passed("value")), scored[0])
        out["score"] = asdict(s)
        out["passed"] = s.passed("value")
    if not out["passed"] and out["why"] is None:
        out["why"] = f"{question.kind}: not passed"
    return out


async def names_of(client, folder_id: str) -> dict[str, str]:
    """The folder's file names by document id, read by code through the
    server, so a value cited to an invoice is located by its file as the
    chat eval locates it."""
    result = await mcp_eval.call_tool(client, "list_invoices", {"folder_id": folder_id})
    if result.is_error or not result.structured_content:
        return {}
    docs = result.structured_content["result"]["documents"]
    return {d["document_id"].lower(): d["original_name"] for d in docs}


async def ask(
    client,
    question: Question,
    specs: list[dict],
    role: llm.ModelRole,
    names: dict[str, str],
    chat=None,
    instructions: str | None = None,
) -> dict:
    """One question over the server, scored; the unit a run saves.
    `instructions` are the server's, which the client sends after SYSTEM."""
    system = mcp_eval.system_with(SYSTEM, instructions)
    done = await mcp_eval.converse(client, question.text, specs, role, system, chat)
    for doc_id, name in names.items():
        done.session.names.setdefault(doc_id, name)
    return {
        "id": question.id,
        "kind": question.kind,
        "model": llm.model_for(role),
        "answer": done.answer,
        "tool_calls": done.tool_calls,
        "turns": done.turns,
        "seconds": done.seconds,
        "error": done.error,
        **judge(question, done),
        "exchange": {
            "calls": done.calls,
            "names": dict(names),
            "instructions": instructions,
        },
    }


def rescore(
    directory: Path, questions: dict[str, Question] | None = None
) -> tuple[list[dict], list[str]]:
    """
    A kept run judged again with no model (`questions` by id, the eval's own
    by default): its results, and the ids of the questions now judged
    otherwise than when it ran.
    """
    data = mcp_eval.load_kept(directory)
    questions = questions or {q.id: q for q in build_questions()}
    results, changed = [], []
    for kept in data["outcomes"]:
        ex = kept["exchange"]
        done = mcp_eval.Exchange(
            answer=kept["answer"],
            session=mcp_eval.session_of(ex["calls"], ex["names"]),
            error=kept["error"],
        )
        verdict = judge(questions[kept["id"]], done)
        before = {k: kept.get(k) for k in verdict}
        if verdict != before:
            changed.append(kept["id"])
        rest = {k: v for k, v in kept.items() if k not in ("passed", "why", "score")}
        results.append({**rest, **verdict})
    return results, changed


class MissingFolders(RuntimeError):
    """A dataset folder has no custom folder in the app, or one that doesn't
    hold exactly its invoices."""


def folder_files() -> dict[str, set[str]]:
    """The file names of each dataset folder's invoices, by the folder's name."""
    names = folder_names()
    out: dict[str, set[str]] = {name: set() for name in names.values()}
    for d in manifest()["documents"]:
        out[names[d["folder"]]].add(Path(d["file"]).name)
    return out


async def folder_ids(client) -> dict[str, str]:
    """
    The id of each dataset folder, by name: a custom folder of that name
    holding its invoices and nothing else, exact copies aside (the tools
    read one copy of a file). The app files each invoice by its vendor, so
    python -m dataset.load --folders makes these before a live run.
    """
    found = await mcp_eval.call_tool(client, "find_folders", {"kind": "custom"})
    ids = {
        f["name"]: f["folder_id"]
        for f in (found.structured_content or {}).get("result", {}).get("folders", [])
    }
    problems = []
    for name, files in sorted(folder_files().items()):
        if name not in ids:
            problems.append(f"{name} (no such folder)")
            continue
        listed = await mcp_eval.call_tool(
            client, "list_documents", {"folder_id": ids[name]}
        )
        documents = (listed.structured_content or {}).get("result", {})
        held = [
            d["original_name"]
            for d in documents.get("documents", [])
            if not d.get("duplicate_of")
        ]
        wrong = [f"lacks {f}" for f in sorted(files - set(held))]
        wrong += [f"also holds {f}" for f in sorted(set(held) - files)]
        wrong += [f"holds {f} twice" for f in sorted(files) if held.count(f) > 1]
        if wrong:
            problems.append(f"{name} ({', '.join(wrong)})")
    if problems:
        raise MissingFolders(
            "the dataset's folders must each be a custom folder holding its "
            "invoices and nothing else; python -m dataset.load --folders --yes "
            "makes them from the invoices in the app: " + "; ".join(problems)
        )
    return ids


async def run_all(
    questions: list[Question],
    role: llm.ModelRole,
    on_unit=None,
    recordings: LiveRecordings | None = None,
    cassettes: Path = CASSETTE_DIR,
):
    from mcp import Client

    results = []
    model = llm.model_for(role)
    async with Client(mcp_eval.server_parameters()) as client:
        instructions = client.instructions
        specs = mcp_eval.tool_specs(await client.list_tools())
        ids = await folder_ids(client)
        names = {}
        for key, name in folder_names().items():
            names[key] = await names_of(client, ids[name])
        for q in questions:
            result, calls = await mcp_eval.recorded(
                lambda q=q: ask(
                    client, q, specs, role, names[q.folder],
                    instructions=instructions,
                ),
                recordings,
                mcp_eval.cassette_path(model, q.id, cassettes, mcp_eval.STAGE),
            )  # fmt: skip
            results.append({**result, "model_calls": calls})
            if on_unit is not None:
                on_unit(q.id, results[-1])
    return results


def report(results: list[dict]) -> str:
    lines = ["| Questions | Passed |", "| --- | --- |"]
    for kind in KINDS:
        rows = [r for r in results if r["kind"] == kind]
        if rows:
            hits = sum(r["passed"] for r in rows)
            lines.append(f"| {kind} | {wilson(hits, len(rows)).text()} |")
    errors = sum(r["error"] is not None for r in results)
    lines.append("")
    lines.append(f"{len(results)} questions; {errors} ended without an answer.")
    return "\n".join(lines)


def main(argv=None, environ=os.environ) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.mcp_eval --pack finance")
    parser.add_argument(
        "--live", action="store_true", help="run it (a live model and the API)"
    )
    parser.add_argument(
        "--model-role", choices=["primary", "fallback"], default="primary"
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--cassettes", type=Path, default=CASSETTE_DIR)
    parser.add_argument("--fresh", action="store_true",
                        help="a live run reuses no recorded reply (a cold pass)")  # fmt: skip
    parser.add_argument(
        "--rescore", type=Path, metavar="DIR",
        help="judge a kept run (its results.json) again, with no model",
    )  # fmt: skip
    names = parser.add_mutually_exclusive_group()
    names.add_argument("--label", help="the run's name (default: date-mcp-finance)")
    names.add_argument("--resume", metavar="NAME", help="carry on the named run")
    args = parser.parse_args(argv)
    if args.rescore is not None:
        return _rescore_main(args.rescore, args.out)
    questions = build_questions()
    if not args.live:
        print(
            f"{len(questions)} questions; pass --live to run them "
            "(a live model and the API)."
        )
        return 2
    if environ.get("INTELLIDOCS_ENV") != "dev":
        print(
            "the MCP eval runs only with INTELLIDOCS_ENV=dev (synthetic data only)",
            file=sys.stderr,
        )
        return 2
    import anyio

    label = args.resume or args.label or f"{date.today().isoformat()}-mcp-finance"
    model = llm.model_for(args.model_role)
    digests = progress.installed_digests(llm._client, [model])
    if digests[model] is None:
        print(f"no installed digest for {model}; is Ollama running?", file=sys.stderr)
        return 2
    try:
        run_progress = progress.Progress.open(
            label,
            progress.fingerprint(
                kind="mcp-finance",
                models=[model],
                units=[q.id for q in questions],
                dataset=progress.json_hash([asdict(q) for q in questions]),
                digests=digests,
                selection={"fresh": args.fresh},
            ),
            resume=args.resume is not None,
        )
    except progress.ResumeRefused as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 2

    def keep(question_id: str, result: dict) -> None:
        end = result["error"] or ("passed" if result["passed"] else "failed")
        run_progress.save(question_id, result, seconds=result["seconds"], end=end)

    todo = [q for q in questions if run_progress.load(q.id) is None]
    recordings = LiveRecordings(llm._client, fresh=args.fresh, expect_digests=digests)
    try:
        anyio.run(run_all, todo, args.model_role, keep, recordings, args.cassettes)
    except Exception as e:
        stop = mcp_eval.stop_of(e)
        if stop is None:
            raise
        print(f"STOPPED: {stop}. Carry on with --resume {label}", file=sys.stderr)
        return 3
    results = [run_progress.load(q.id) for q in questions]
    calls = total_calls(r.get("model_calls") for r in results)
    table = mcp_eval.with_calls(report(results), calls, args.fresh)
    print(table)
    out = args.out or mcp_eval.RESULTS_DIR / label
    payload = {
        "model": model,
        "server_instructions": mcp_eval.kept_instructions(
            [r.get("exchange") for r in results]
        ),
        "model_calls": calls,
        "fresh": args.fresh,
        "outcomes": results,
    }
    mcp_eval.write_results(out, payload, table, PACK)
    print(f"wrote {out / 'results.json'} and {out / 'report.md'}")
    run_progress.finish()
    return 0


def _rescore_main(directory: Path, out: Path | None) -> int:
    try:
        results, changed = rescore(directory)
    except (OSError, ValueError) as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 2
    table = report(results)
    print(table)
    kept = mcp_eval.load_kept(directory)
    out = out or mcp_eval.RESULTS_DIR / f"{directory.name}-rescore"
    mcp_eval.write_results(out, {**kept, "outcomes": results}, table, PACK)
    return mcp_eval._said(changed, len(results))
