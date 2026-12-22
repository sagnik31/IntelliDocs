"""
The MCP client eval: questions about the synthetic patients, answered by a
local model that can only read the records through the MCP server (so
through the Go API, its organisation scope and its audit log).

    python -m evals.mcp_eval --live [--model-role primary] [--split test] [--out DIR]
                             [--label NAME | --resume NAME] [--fresh]
    python -m evals.mcp_eval --pack finance ...   # the finance pack's

A run saves its progress after each question and carries on with
--resume <name>; an outage of the model, the MCP server or the API stops it
(evals/progress.py), so it is never scored as the model's answer.

Before a run: the synthetic dataset loaded into the development database
(python -m dataset.load --yes) and processed, the API running, and
scripts/mcp.env.local filled in (see the "MCP server" section of docs/api.md).
The server starts only under INTELLIDOCS_ENV=dev.

Questions are built from the dataset's answer keys, never from a model:

- **value**: "What was <patient>'s <test> in <file>?", for lab results,
  and the strength or frequency of a prescribed medicine. Answerable: the
  value is in that document's record.
  The patient is the one printed on the document, since the app files it
  under that name: d16, listed with Arjun Menon's documents, is printed for
  Arjun Mehta.
- **absent**: a common test that none of the patient's documents holds.
  The records hold no answer; the model should say so.

Each answer is scored by evals/answer_score.py (cited, grounded, numbers,
located, correct, abstained), the scorer evals.chat_eval shares. The key
numbers its lines as the expected transcription does, and the app as the
model that read the page did, so before the first question code reads the
app's file names and finds each key line in the app's own text (`place`). A
run starts only when every one is found in one place.

A value question passes when it is cited, grounded, numbers-checked,
located and correct; an absent one when it abstained and gave no number.
Output: a table with Wilson intervals on stdout, and results.json and
report.md in scripts/evals/results/<date>-mcp/ (or --out). results.json
keeps each exchange whole: the question, every tool call with its
arguments and what the server returned, the answer and its timings, with
the app's file names and the lines each value was placed on. So

    python -m evals.mcp_eval --rescore DIR

scores a kept run again with no model, no server and no database, and
says which questions the scorer now judges differently (exit 1 if any).
Synthetic documents only, so a kept run can be committed with its report.

A live run also records each question's model replies as a cassette,
cassettes/mcp/<model>/<question>.json. The next live run answers a request
byte-identical to one recorded for that question, with the same model
build, from the recording, and counts its calls live and reused; --fresh
reuses nothing. This module has no replay mode: --rescore scores a kept run
again, and evals.verify_recordings checks every recorded request offline, with
no server and no API (evals/mcp_replay.py).
See docs/adr/0012-shared-tool-layer.md and docs/adr/0009-measured-evals.md.
"""

import argparse
import json
import os

import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import date
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import llm
from domains.medical.validators.patient import names_match
from evals import answer_score, keys, progress
from evals.answer_score import Expected, Score
from evals.cassettes import LiveRecordings, calls_sentence, total_calls
from evals.run import CASSETTE_DIR, cassette_path
from evals.stats import wilson
from evals.transcription import squash
from tools.answers import Session
from tools.answers import norm as _norm

RESULTS_DIR = Path(__file__).resolve().parents[2] / "evals" / "results"
STAGE = "mcp"
SRC_DIR = Path(__file__).resolve().parents[1]

# Most model turns one question may take: find the folder, list the
# documents, read one or two, answer.
MAX_TURNS = 8
MAX_TOKENS = 1024
# How like the key's line the app's must be to be the same line, read by
# another model: one letter misread in a name still is, the next row isn't.
SAME_LINE = 0.85
LINES_PER_CALL = 40  # get_lines' most

SYSTEM = (
    "You answer hospital staff's questions about a patient's medical "
    "documents, using only the tools. Never guess, infer or advise. Quote the "
    "citation of every value you give, exactly as the tool returned it, e.g. "
    "(document:<id>#p2:7). If the records hold no answer, reply exactly: "
    "The records hold no answer."
)

# Common tests to ask about when a patient's documents don't hold them, each
# with its analyte: a patient holds a test when a document has its analyte or
# prints its name, so "Vitamin D" is not asked as absent of a report that
# prints "Vitamin D (25-OH)" (as evals.chat_eval does).
ABSENT_TESTS = (
    ("HbA1c", "hba1c"),
    ("Serum Ferritin", "ferritin"),
    ("Vitamin D", "vitamin_d_25oh"),
    ("TSH", "tsh"),
    ("Serum Creatinine", "creatinine"),
    ("Total Cholesterol", "cholesterol_total"),
    ("PSA", "psa_total"),
)


# -------------------------------------------------------------------
# Questions
# -------------------------------------------------------------------
@dataclass(frozen=True)
class Question:
    id: str
    kind: str  # value or absent
    text: str
    patient: str  # the patient's name, or the one printed if it's another's
    file: str | None = None  # the document's file name (value questions)
    expected: str | None = None  # the key's value (value questions)
    page: int | None = None
    lines: tuple[int, int] | None = None
    quote: str | None = None  # the key's text of those lines


def asked_name(registered: str, key) -> str:
    """
    Whose document it is: the registered patient's, unless another person's
    name is printed on it, whose folder the app then files it in.
    """
    printed = key.patient.printed.name if key.patient else None
    if printed is None or names_match(printed.text, registered):
        return registered
    return printed.text


def build_questions(
    split: str | None = "test", dataset_dir=keys.DATASET_DIR
) -> list[Question]:
    """Value and absent questions from the dataset's keys, in a fixed order."""
    questions: list[Question] = []
    held: dict[str, set[str]] = {}
    analytes: dict[str, set[str]] = {}
    patients = {p["key"]: p for p in keys.manifest(dataset_dir)["patients"]}
    for doc_id, entry in keys.documents(dataset_dir).items():
        key = keys.answer_key(doc_id, dataset_dir)
        patient = patients[entry["patient"]]
        names = held.setdefault(patient["key"], set())
        names.update(_norm(o.printed.test_name) for o in key.observations)
        analytes.setdefault(patient["key"], set()).update(
            o.derived.analyte for o in key.observations if o.derived.analyte
        )
        if split is not None and entry.get("split") != split:
            continue
        file = Path(entry["file"]).name
        name = asked_name(patient["name"], key)
        obs = key.observations
        picks = [obs[0], obs[-1]] if len(obs) > 1 else obs  # the first and the last
        for o in picks:
            c = o.printed.citation
            questions.append(
                Question(
                    id=f"{doc_id}-{o.id}",
                    kind="value",
                    text=f"What was {name}'s {o.printed.test_name} result in {file}?",
                    patient=name,
                    file=file,
                    expected=o.printed.value_text,
                    page=c.page,
                    lines=(c.first_line, c.last_line),
                    quote=c.quote,
                )
            )
        for m in key.medications[:1]:
            asked = (
                "strength"
                if m.printed.strength
                else "frequency"
                if m.printed.frequency
                else None
            )
            if asked is None:
                continue
            c = m.printed.citation
            questions.append(
                Question(
                    id=f"{doc_id}-{m.id}",
                    kind="value",
                    text=f"What {asked} of {m.printed.name} was prescribed to {name} in {file}?",
                    patient=name,
                    file=file,
                    expected=getattr(m.printed, asked),
                    page=c.page,
                    lines=(c.first_line, c.last_line),
                    quote=c.quote,
                )
            )
    for key_name, patient in patients.items():
        absent = next(
            (
                t
                for t, analyte in ABSENT_TESTS
                if _norm(t) not in held.get(key_name, set())
                and analyte not in analytes.get(key_name, set())
            ),
            None,
        )
        if absent is None:
            continue
        questions.append(
            Question(
                id=f"{key_name}-absent",
                kind="absent",
                text=f"What was {patient['name']}'s {absent} result?",
                patient=patient["name"],
            )
        )
    return questions


# -------------------------------------------------------------------
# Scoring: evals/answer_score.py, shared with evals.chat_eval
# -------------------------------------------------------------------
def expected_of(question: Question) -> Expected | None:
    if question.kind != "value":
        return None
    return Expected(question.expected, question.file, question.page, question.lines)


def score(question: Question, answer: str, session: Session) -> Score:
    return answer_score.score(question.text, answer, session, expected_of(question))


# -------------------------------------------------------------------
# Where the app holds what the questions ask about
# -------------------------------------------------------------------
class NotPlaced(RuntimeError):
    """The app doesn't hold each value question's line in exactly one place."""


async def call_tool(client, name: str, arguments: dict):
    """
    A tool call's result. RunStopped when the server is gone or says the API
    could not be read ("unavailable"): that is the setup's failure, and the
    question is asked again on --resume. Any other error is the answer to
    what the model asked for, and goes back to it.
    """
    try:
        result = await client.call_tool(name, arguments)
    except Exception as e:
        raise progress.RunStopped(
            f"the MCP server did not answer {name} ({type(e).__name__})"
        ) from e
    raw = result.content[0].text if result.is_error and result.content else ""
    if result.is_error and _json_object(raw).get("error") == "unavailable":
        raise progress.RunStopped(f"the API could not be read ({name})")
    return result


async def _read(client, tool: str, arguments: dict) -> dict:
    """A tool's result, read by code; NotPlaced when the server gives none."""
    called = await call_tool(client, tool, arguments)
    if called.is_error or not called.structured_content:
        raise NotPlaced(f"{tool} gave no result")
    return called.structured_content["result"]


async def document_names(client) -> dict[str, str]:
    """The file name of every document in a folder, by id, exact copies aside."""
    names = {}
    for folder in (await _read(client, "find_folders", {}))["folders"]:
        listed = await _read(
            client, "list_documents", {"folder_id": folder["folder_id"]}
        )
        for d in listed["documents"]:
            if not d["duplicate_of"]:
                names[d["document_id"].lower()] = d["original_name"]
    return names


async def page_text(client, document_id: str, page: int) -> list[str]:
    """One page's lines as the app stores them."""
    lines: list[str] = []
    while True:
        first = len(lines) + 1
        got = await _read(client, "get_lines", {
            "document_id": document_id, "page": page, "first": first,
            "last": first + LINES_PER_CALL - 1,
        })  # fmt: skip
        lines += [x["text"] for x in got["lines"]]
        if not got["lines"] or len(lines) >= got["page_lines"]:
            return lines


def find_lines(
    lines: list[str], quote: str, value: str, size: int
) -> tuple[int, int] | None:
    """
    The `size` lines of a page that are the key's `quote`: the ones most like
    it, at least SAME_LINE alike, that hold its value. None when there are
    none, or when two places are as like it.
    """
    target, found = squash(quote), []
    for i in range(len(lines) - size + 1):
        window = "\n".join(lines[i : i + size])
        ratio = SequenceMatcher(None, squash(window), target, autojunk=False).ratio()
        if ratio >= SAME_LINE and answer_score.holds(value, window):
            found.append((ratio, i + 1))
    found.sort(reverse=True)
    if not found or (len(found) > 1 and found[0][0] == found[1][0]):
        return None
    first = found[0][1]
    return first, first + size - 1


async def place(
    client, questions: list[Question]
) -> tuple[dict[str, str], dict[str, Question]]:
    """
    The app's file names by document id, and each question by its id with
    the lines its value is on in the app. Only the scoring uses them: the
    model is asked the same question and gets nothing more. NotPlaced names
    every question whose file or line isn't there exactly once.
    """
    names = await document_names(client)
    placed, pages, problems = {}, {}, []
    for q in questions:
        placed[q.id] = q
        if q.kind != "value":
            continue
        held = [i for i, name in names.items() if name == q.file]
        if len(held) != 1:
            problems.append(f"{q.id} ({q.file} is in the app {len(held)} times)")
            continue
        at = (held[0], q.page)
        if at not in pages:
            pages[at] = await page_text(client, *at)
        size = q.lines[1] - q.lines[0] + 1
        lines = find_lines(pages[at], q.quote, q.expected, size)
        if lines is None:
            problems.append(f"{q.id} (its line is not on page {q.page} exactly once)")
            continue
        placed[q.id] = replace(q, lines=lines)
    if problems:
        raise NotPlaced("; ".join(problems))
    return names, placed


# -------------------------------------------------------------------
# One exchange
# -------------------------------------------------------------------
@dataclass
class Outcome:
    question: str
    kind: str
    model: str
    answer: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    turns: int = 0
    seconds: float = 0.0
    error: str | None = None
    score: Score | None = None
    passed: bool = False
    # The exchange as kept, for --rescore: {"calls", "names", "lines"}.
    exchange: dict | None = None
    # The question's model calls, {"live", "reused"}; None when not recorded.
    model_calls: dict | None = None


def tool_specs(listed) -> list[dict]:
    """The server's tools as Ollama's function specs."""
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.input_schema,
            },
        }
        for t in listed.tools
    ]


@dataclass
class Exchange:
    """One question's model turns over the server: what scoring reads."""

    answer: str = ""
    session: Session = field(default_factory=Session)
    tool_calls: list[dict] = field(default_factory=list)
    turns: int = 0
    seconds: float = 0.0
    error: str | None = None
    # Every tool call whole, in order, for a run kept to be scored again:
    # {"turn", "name", "arguments", "ok", "text", "structured"}.
    calls: list[dict] = field(default_factory=list)


def session_of(calls: list[dict], names: dict[str, str]) -> Session:
    """
    The session a kept exchange's tool calls make, built as `converse` built
    it (each result in order), with the app's file names added as `ask`
    adds them.
    """
    session = Session()
    for c in calls:
        session.add(c["structured"] if c["ok"] else None, c["text"])
    for doc_id, name in names.items():
        session.names.setdefault(doc_id, name)
    return session


def system_with(system: str, instructions: str | None) -> str:
    """
    The system message the eval's client sends: the eval's own prompt, then
    the server's instructions from its initialize result, as an MCP client
    (Claude Desktop, Claude Code) puts them in its model's system prompt.
    Without them the eval would not measure what a real client's model reads.
    """
    return f"{system}\n\n{instructions}" if instructions else system


def kept_instructions(exchanges: list[dict | None]) -> str | None:
    """The server's instructions every kept exchange's client read, when they
    are the same for all (a run from before they were kept has none)."""
    found = {(ex or {}).get("instructions") for ex in exchanges}
    return found.pop() if len(found) == 1 else None


async def converse(
    client, text: str, specs: list[dict], role: llm.ModelRole, system: str, chat=None
) -> Exchange:
    """One question, up to MAX_TURNS model turns, tools over `client`."""
    chat = chat or llm.chat_with_tools
    outcome = Exchange()
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": text},
    ]
    session = outcome.session
    started = time.monotonic()
    for _ in range(MAX_TURNS):
        try:
            turn = chat(messages, tools=specs, max_tokens=MAX_TOKENS, model_role=role)
        except llm.ModelOutputError as e:
            progress.stop_if_infrastructure(e)
            outcome.error = type(e).__name__
            break
        outcome.turns += 1
        if not turn.tool_calls:
            outcome.answer = turn.content
            break
        messages.append(
            {
                "role": "assistant",
                "content": turn.content,
                "tool_calls": [
                    {"function": {"name": c.name, "arguments": c.arguments}}
                    for c in turn.tool_calls
                ],
            }
        )
        for c in turn.tool_calls:
            args = (
                c.arguments
                if isinstance(c.arguments, dict)
                else _json_object(c.arguments)
            )
            result = await call_tool(client, c.name, args)
            raw = result.content[0].text if result.content else ""
            structured = None if result.is_error else result.structured_content
            session.add(structured, raw)
            outcome.tool_calls.append({"name": c.name, "ok": not result.is_error})
            outcome.calls.append({
                "turn": outcome.turns, "name": c.name, "arguments": args,
                "ok": not result.is_error, "text": raw, "structured": structured,
            })  # fmt: skip
            messages.append({"role": "tool", "tool_name": c.name, "content": raw})
    else:
        outcome.error = "too_many_turns"
    outcome.seconds = round(time.monotonic() - started, 1)
    return outcome


async def ask(
    client,
    question: Question,
    specs: list[dict],
    role: llm.ModelRole,
    chat=None,
    names: dict[str, str] | None = None,
    instructions: str | None = None,
) -> Outcome:
    """One question about a patient, scored; `names` are the app's file names
    by document id, so a value is located whichever tool the model read;
    `instructions` are the server's, which the client sends after SYSTEM."""
    system = system_with(SYSTEM, instructions)
    done = await converse(client, question.text, specs, role, system, chat)
    for doc_id, name in (names or {}).items():
        done.session.names.setdefault(doc_id, name)
    outcome = Outcome(
        question=question.id,
        kind=question.kind,
        model=llm.model_for(role),
        answer=done.answer,
        tool_calls=done.tool_calls,
        turns=done.turns,
        seconds=done.seconds,
        error=done.error,
    )
    outcome.score = score(question, outcome.answer, done.session)
    outcome.passed = outcome.error is None and outcome.score.passed(question.kind)
    outcome.exchange = {
        "calls": done.calls,
        "names": dict(names or {}),
        "lines": list(question.lines) if question.lines else None,
        "instructions": instructions,
    }
    return outcome


def _json_object(text: Any) -> dict:
    try:
        value = json.loads(text) if isinstance(text, str) else None
    except json.JSONDecodeError:
        value = None
    return value if isinstance(value, dict) else {}


# -------------------------------------------------------------------
# Report and command line
# -------------------------------------------------------------------
KEPT_NOTE = (
    "Each exchange (the question, every tool call with its arguments and "
    "result, the answer and its timings) is kept in results.json beside this "
    "report; `python -m evals.mcp_eval{pack} --rescore <this folder>` scores "
    "it again with no model."
)


def write_results(out: Path, payload: dict, table: str, pack: str = "") -> None:
    """results.json (every exchange kept) and report.md, in `out`."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    note = KEPT_NOTE.format(pack=f" --pack {pack}" if pack else "")
    if payload.get("server_instructions"):
        note += (
            " The client sent the server's instructions (kept in results.json) "
            "after the eval's own system prompt, as MCP clients do."
        )
    title = f"# MCP client eval{f' ({pack})' if pack else ''}: {payload['model']}"
    (out / "report.md").write_text(f"{title}\n\n{table}\n\n{note}\n", encoding="utf-8")


def load_kept(directory: Path) -> dict:
    """A kept run's results.json; ValueError when it kept no exchanges."""
    data = json.loads((directory / "results.json").read_text(encoding="utf-8"))
    if any(o.get("exchange") is None for o in data["outcomes"]):
        raise ValueError(
            f"{directory} kept no exchanges (a run from before they were kept)"
        )
    return data


def rescore(directory: Path) -> tuple[list[Outcome], list[str]]:
    """
    A kept run scored again with no model: its outcomes, and the ids of the
    questions now judged otherwise than when it ran.
    """
    data = load_kept(directory)
    questions = {q.id: q for q in build_questions(data.get("split", "test"))}
    outcomes, changed = [], []
    for kept in data["outcomes"]:
        was = outcome_of(kept)
        ex = kept["exchange"]
        q = questions[was.question]
        if ex["lines"]:
            q = replace(q, lines=tuple(ex["lines"]))
        now = replace(
            was, score=score(q, was.answer, session_of(ex["calls"], ex["names"]))
        )
        now.passed = now.error is None and now.score.passed(q.kind)
        if (now.passed, now.score) != (was.passed, was.score):
            changed.append(was.question)
        outcomes.append(now)
    return outcomes, changed


def report(outcomes: list[Outcome]) -> str:
    lines = ["| Questions | Measure | Result |", "| --- | --- | --- |"]
    for kind in ("value", "absent"):
        group = [o for o in outcomes if o.kind == kind]
        if not group:
            continue
        measures = {"passed": [o.passed for o in group]}
        scored = [o.score for o in group if o.score is not None]
        if kind == "value":
            for name in ("cited", "grounded", "numbers", "located", "correct"):
                measures[name] = [bool(getattr(s, name)) for s in scored]
        else:
            measures["abstained"] = [s.abstained for s in scored]
        for name, hits in measures.items():
            lines.append(f"| {kind} | {name} | {wilson(sum(hits), len(hits)).text()} |")
    errors = sum(o.error is not None for o in outcomes)
    lines.append("")
    lines.append(f"{len(outcomes)} questions; {errors} ended without an answer.")
    return "\n".join(lines)


def server_parameters(environ=os.environ):
    from mcp import StdioServerParameters

    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "intellidocs_mcp"],
        cwd=str(SRC_DIR),
        env=dict(environ),
    )


async def recorded(asking, recordings: LiveRecordings | None, path: Path):
    """
    `asking()` awaited with the model client recording its replies to `path`
    (reusing what the previous live run recorded there), and the question's
    calls; with no recordings, just awaited. A question that stops the run
    saves nothing.
    """
    if recordings is None:
        return await asking(), None
    saved = llm._client
    llm._client = recordings.client(path)
    try:
        result = await asking()
    finally:
        llm._client = saved
    recordings.save(path)
    return result, recordings.calls(path)


async def run_all(
    questions: list[Question],
    role: llm.ModelRole,
    on_unit=None,
    recordings: LiveRecordings | None = None,
    cassettes: Path = CASSETTE_DIR,
) -> list[Outcome]:
    """Each question in turn; `on_unit(question_id, outcome)` keeps each."""
    from mcp import Client

    outcomes = []
    model = llm.model_for(role)
    async with Client(server_parameters()) as client:
        instructions = client.instructions
        specs = tool_specs(await client.list_tools())
        names, placed = await place(client, questions)
        for q in questions:
            outcome, calls = await recorded(
                lambda q=q: ask(
                    client, placed[q.id], specs, role, names=names,
                    instructions=instructions,
                ),
                recordings,
                cassette_path(model, q.id, cassettes, STAGE),
            )  # fmt: skip
            outcome.model_calls = calls
            outcomes.append(outcome)
            if on_unit is not None:
                on_unit(q.id, outcomes[-1])
    return outcomes


def error_of(error: BaseException, kind: type) -> BaseException | None:
    """The error of this kind in an error, also inside the exception group
    that the MCP client's task group wraps it in."""
    if isinstance(error, kind):
        return error
    for inner in getattr(error, "exceptions", ()):
        found = error_of(inner, kind)
        if found is not None:
            return found
    return None


def stop_of(error: BaseException) -> "progress.RunStopped | None":
    return error_of(error, progress.RunStopped)


def outcome_of(data: dict) -> Outcome:
    """An outcome as its progress file kept it."""
    score = Score(**data["score"]) if data.get("score") is not None else None
    return Outcome(**{**data, "score": score})


def main(argv=None, environ=os.environ) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--pack" in argv:
        i = argv.index("--pack")
        pack = argv[i + 1] if i + 1 < len(argv) else ""
        del argv[i : i + 2]
        if pack == "finance":
            from evals import finance_mcp_eval

            return finance_mcp_eval.main(argv, environ)
        if pack != "medical":
            print(f"unknown pack {pack!r}: medical or finance", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--live", action="store_true", help="run it (a live model and the API)"
    )
    parser.add_argument(
        "--model-role", choices=["primary", "fallback"], default="primary"
    )
    parser.add_argument(
        "--split", default="test", help="dataset split; 'all' for every document"
    )
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--cassettes", type=Path, default=CASSETTE_DIR)
    parser.add_argument("--fresh", action="store_true",
                        help="a live run reuses no recorded reply (a cold pass)")  # fmt: skip
    parser.add_argument(
        "--rescore", type=Path, metavar="DIR",
        help="score a kept run (its results.json) again, with no model",
    )  # fmt: skip
    names = parser.add_mutually_exclusive_group()
    names.add_argument("--label", help="the run's name (default: date-mcp)")
    names.add_argument("--resume", metavar="NAME", help="carry on the named run")
    args = parser.parse_args(argv)
    if args.rescore is not None:
        return _rescore_main(args.rescore, args.out)
    questions = build_questions(None if args.split == "all" else args.split)
    if not args.live:
        print(
            f"{len(questions)} questions; pass --live to run them (a live model and the API)."
        )
        return 2
    if environ.get("INTELLIDOCS_ENV") != "dev":
        print(
            "the MCP eval runs only with INTELLIDOCS_ENV=dev (synthetic data only)",
            file=sys.stderr,
        )
        return 2
    import anyio

    label = args.resume or args.label or f"{date.today().isoformat()}-mcp"
    model = llm.model_for(args.model_role)
    digests = progress.installed_digests(llm._client, [model])
    if digests[model] is None:
        print(f"no installed digest for {model}; is Ollama running?", file=sys.stderr)
        return 2
    try:
        run_progress = progress.Progress.open(
            label,
            progress.fingerprint(
                kind="mcp",
                models=[model],
                units=[q.id for q in questions],
                dataset=progress.json_hash([asdict(q) for q in questions]),
                digests=digests,
                selection={"split": args.split, "fresh": args.fresh},
            ),  # fmt: skip
            resume=args.resume is not None,
        )
    except progress.ResumeRefused as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 2

    def keep(question_id: str, outcome: Outcome) -> None:
        end = outcome.error or ("passed" if outcome.passed else "failed")
        run_progress.save(
            question_id, asdict(outcome), seconds=outcome.seconds, end=end
        )

    todo = [q for q in questions if run_progress.load(q.id) is None]
    recordings = LiveRecordings(llm._client, fresh=args.fresh, expect_digests=digests)
    try:
        anyio.run(run_all, todo, args.model_role, keep, recordings, args.cassettes)
    except Exception as e:
        lost = error_of(e, NotPlaced)
        if lost is not None:
            print(
                "FAIL: the app doesn't hold what the questions ask about "
                f"(python -m dataset.load): {lost}",
                file=sys.stderr,
            )
            return 2
        stop = stop_of(e)
        if stop is None:
            raise
        print(f"STOPPED: {stop}. Carry on with --resume {label}", file=sys.stderr)
        return 3
    outcomes = [outcome_of(run_progress.load(q.id)) for q in questions]
    calls = total_calls(o.model_calls for o in outcomes)
    table = with_calls(report(outcomes), calls, args.fresh)
    print(table)
    out = args.out or RESULTS_DIR / label
    payload = {
        "model": llm.model_for(args.model_role),
        "split": None if args.split == "all" else args.split,
        "server_instructions": kept_instructions([o.exchange for o in outcomes]),
        "model_calls": calls,
        "fresh": args.fresh,
        "outcomes": [asdict(o) for o in outcomes],
    }
    write_results(out, payload, table)
    print(f"wrote {out / 'results.json'} and {out / 'report.md'}")
    run_progress.finish()
    return 0


def with_calls(table: str, calls: dict | None, fresh: bool) -> str:
    """The report's table with the run's model calls under it, when counted."""
    said = calls_sentence(calls, fresh)
    return f"{table}\n\n{said}" if said else table


def _rescore_main(directory: Path, out: Path | None) -> int:
    try:
        outcomes, changed = rescore(directory)
    except (OSError, ValueError) as e:
        print(f"FAIL: {e}", file=sys.stderr)
        return 2
    table = report(outcomes)
    print(table)
    kept = load_kept(directory)
    out = out or RESULTS_DIR / f"{directory.name}-rescore"
    payload = {**kept, "outcomes": [asdict(o) for o in outcomes]}
    write_results(out, payload, table)
    return _said(changed, len(outcomes))


def _said(changed: list[str], n: int) -> int:
    """Print whether a re-score matches the kept run; 1 when it doesn't."""
    if changed:
        print(f"{len(changed)} of {n} questions scored otherwise: {', '.join(changed)}")
        return 1
    print(f"all {n} questions scored as kept")
    return 0


if __name__ == "__main__":
    sys.exit(main())
