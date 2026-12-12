"""
The MCP client eval's questions, scoring and one exchange, with a scripted
model over the real server and a fake API. The eval itself is not run: it
needs a live model and a loaded database.
"""

import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import anyio
import httpx
import pytest
from mcp import Client

import llm
from evals import keys, mcp_eval
from evals.cassettes import LiveRecordings
from evals.mcp_eval import Question, Session, score
from intellidocs_mcp import server as mcp_server
from intellidocs_mcp.api import ApiClient, Credentials
from test_mcp_server import DOC, EMAIL, PASSWORD, PATIENT, FakeApi
from test_review import flagged_record

HB = Question(
    id="d99-obs-1",
    kind="value",
    text="What was Asha Rao's Haemoglobin result in cbc.pdf?",
    patient="Asha Rao",
    file="cbc.pdf",
    expected="10.4",
    page=1,
    lines=(8, 8),
)
ABSENT = Question(
    id="asha-absent",
    kind="absent",
    text="What was Asha Rao's HbA1c result?",
    patient="Asha Rao",
)
LINE = f"document:{DOC}#p1:8"


def session(*cites, text=("| Haemoglobin | 10.4 L | g/dL | 12.0 - 15.0 |",)):
    """A session in which a tool returned each cite with the text as its entry."""
    s = Session(names={DOC: "cbc.pdf"})
    for c in cites:
        s.add({"citations": [c], "result": {"cite": c, "line": " ".join(text)}}, "")
    s.text.extend(text)
    return s


# -------------------------------------------------------------------
# Questions
# -------------------------------------------------------------------
def test_questions_come_from_the_keys_in_a_fixed_order():
    first, again = mcp_eval.build_questions(), mcp_eval.build_questions()
    assert first == again
    kinds = {q.kind for q in first}
    assert kinds == {"value", "absent"}
    for q in first:
        if q.kind == "value":
            assert q.expected and q.file and q.page and q.lines[0] <= q.lines[1]
            assert q.patient in q.text and q.file in q.text


def test_a_question_names_the_person_the_document_is_printed_for():
    from evals import keys

    registered = {p["key"]: p["name"] for p in keys.manifest()["patients"]}
    documents = keys.documents()
    values = [q for q in mcp_eval.build_questions(None) if q.kind == "value"]
    others = {}
    for q in values:
        doc_id = q.id.split("-")[0]
        if q.patient != registered[documents[doc_id]["patient"]]:
            others.setdefault(doc_id, set()).add(q.patient)
    # d16 is the dataset's one report printed for someone else; a title before
    # the patient's own name ("Mr. Arjun Menon") changes nothing.
    assert others == {"d16": {"Arjun Mehta"}}


def test_an_absent_question_asks_for_a_test_none_of_the_patients_documents_holds():
    from evals import keys

    absent = [q for q in mcp_eval.build_questions(None) if q.kind == "absent"]
    assert absent
    for q in absent:
        patient = next(p for p in keys.manifest()["patients"] if p["name"] == q.patient)
        held = {
            mcp_eval._norm(o.printed.test_name)
            for doc_id, entry in keys.documents().items()
            if entry["patient"] == patient["key"]
            for o in keys.answer_key(doc_id).observations
        }
        asked = q.text.removeprefix(f"What was {q.patient}'s ").removesuffix(" result?")
        assert mcp_eval._norm(asked) not in held
        analytes = {
            o.derived.analyte
            for doc_id, entry in keys.documents().items()
            if entry["patient"] == patient["key"]
            for o in keys.answer_key(doc_id).observations
        }
        assert dict(mcp_eval.ABSENT_TESTS)[asked] not in analytes


def test_a_test_printed_under_another_name_is_not_asked_as_absent():
    # A live run asked Arjun for Vitamin D (his d25 prints "Vitamin D (25-OH)")
    # and Kabir for HbA1c (his d18 prints "Glycated Haemoglobin (HbA1c)").
    absent = {q.id: q.text for q in mcp_eval.build_questions() if q.kind == "absent"}
    assert "Vitamin D" not in absent.get("arjun-absent", "")
    assert "HbA1c" not in absent.get("kabir-absent", "")


def test_the_split_narrows_the_value_questions_only():
    every, tests = mcp_eval.build_questions(None), mcp_eval.build_questions("test")
    assert len([q for q in tests if q.kind == "value"]) < len(
        [q for q in every if q.kind == "value"]
    )
    assert [q for q in tests if q.kind == "absent"] == [
        q for q in every if q.kind == "absent"
    ]


# -------------------------------------------------------------------
# Scoring
# -------------------------------------------------------------------
def test_a_cited_grounded_correct_answer_passes():
    s = score(HB, f"Haemoglobin was 10.4 g/dL ({LINE}).", session(LINE))
    assert (s.cited, s.grounded, s.numbers, s.located, s.correct) == (True,) * 5
    assert s.passed("value")


def test_a_citation_no_tool_returned_is_not_grounded():
    s = score(HB, f"Haemoglobin was 10.4 ({LINE}).", session(f"document:{DOC}#p1:9"))
    assert s.cited and not s.grounded and not s.passed("value")


def test_a_citation_inside_a_returned_range_is_grounded():
    s = score(HB, f"10.4 ({LINE})", session(f"document:{DOC}#p1:5-12"))
    assert s.grounded and s.located


def test_a_value_inside_a_longer_number_is_not_correct():
    key = Question(**{**HB.__dict__, "expected": "132"})
    s = score(key, f"It was 1132 ({LINE}).", session(LINE, text=("| Na | 1132 |",)))
    assert not s.correct and not s.passed("value")


def test_a_wide_citation_does_not_locate_the_value():
    wide = f"document:{DOC}#p1:1-40"
    s = score(HB, f"Haemoglobin was 10.4 ({wide}).", session(wide))
    assert s.grounded and not s.located and not s.passed("value")


def test_the_value_must_be_in_what_a_tool_returned_for_the_cited_lines():
    other = f"document:{DOC}#p1:20"
    s = Session(names={DOC: "cbc.pdf"})
    s.add(
        {"citations": [LINE], "result": {"cite": LINE, "line": "Haemoglobin 9.9"}}, ""
    )
    s.add({"citations": [other], "result": {"cite": other, "line": "MCV 10.4"}}, "")
    s.text.extend(["Haemoglobin 9.9", "MCV 10.4"])
    got = score(HB, f"Haemoglobin was 10.4 ({LINE}).", s)
    assert got.located and not got.correct


def test_whole_word_matching():
    from tools.answers import whole_word

    assert whole_word("10.4", "was 10.4.") and whole_word("1-0-1", "take 1-0-1 daily")
    assert not whole_word("132", "1132") and not whole_word("13.2", "13.25")
    assert not whole_word("5", "0.5")


def test_a_number_the_tools_never_returned_fails_the_number_check():
    s = score(HB, f"Haemoglobin was 10.4, up from 9.1 ({LINE}).", session(LINE))
    assert not s.numbers and s.unknown_numbers == ["9.1"]


def test_an_uncited_answer_fails_even_when_right():
    s = score(HB, "Haemoglobin was 10.4 g/dL.", session(LINE))
    # Correct only counts a value read from the lines the answer cites.
    assert not s.correct and not s.cited and not s.passed("value")


@pytest.mark.parametrize(
    "said,correct",
    [
        ("It was 1-0-1", True),
        ("On 12-03-2025 it was 1-0-1", True),
        ("It was 1-1-1, not 1-0-1", False),
    ],
)
def test_a_dose_schedule_is_a_value_and_a_date_is_not(said, correct):
    q = replace(HB, text="What frequency was prescribed in cbc.pdf?", expected="1-0-1")
    row = "| Tab. A | 1-0-1 | 1-1-1 | 12-03-2025 |"
    assert score(q, f"{said} ({LINE}).", session(LINE, text=(row,))).correct is correct


def test_the_wrong_document_is_not_located():
    s = score(
        HB,
        f"10.4 ({LINE})",
        Session(cites=session(LINE).cites, text=["10.4"], names={DOC: "other.pdf"}),
    )
    assert s.grounded and not s.located


def test_abstaining_passes_an_absent_question_and_fails_a_value_one():
    s = score(ABSENT, "The records hold no answer.", session())
    assert s.abstained and s.passed("absent")
    s = score(HB, "The records hold no answer.", session(LINE))
    assert not s.passed("value")


def test_an_abstention_with_a_citation_or_a_number_is_not_one():
    assert not score(
        ABSENT, f"The records hold no answer ({LINE}).", session(LINE)
    ).abstained
    assert not score(
        ABSENT, "The records hold no answer; it was 6.2.", session()
    ).passed("absent")


def test_the_report_gives_intervals_per_measure():
    outcome = mcp_eval.Outcome(question=HB.id, kind="value", model="m", passed=True)
    outcome.score = score(HB, f"10.4 ({LINE})", session(LINE))
    text = mcp_eval.report([outcome])
    assert "| value | passed | 1/1 (100.0%" in text and "| value | located |" in text
    assert "1 questions; 0 ended without an answer." in text


# -------------------------------------------------------------------
# One exchange: a scripted model, the real server, a fake API
# -------------------------------------------------------------------
class Script:
    """A model that makes the given tool calls, then answers."""

    def __init__(self, calls, answer):
        self.turns = [[llm.ToolCall(n, a) for n, a in calls], answer]

    def __call__(self, messages, *, tools, max_tokens, model_role):
        assert {t["function"]["name"] for t in tools} >= {"find_folders", "get_item"}
        step = self.turns.pop(0)
        if isinstance(step, list):
            return llm.ToolTurn("m", model_role, "", tuple(step))
        return llm.ToolTurn("m", model_role, step, ())


def exchange(script, question, fake=None):
    fake = fake or FakeApi(flagged_record())
    client = ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(fake.handler),
    )

    async def go():
        async with Client(mcp_server.build_server(client)) as c:
            specs = mcp_eval.tool_specs(await c.list_tools())
            return await mcp_eval.ask(c, question, specs, "primary", chat=script)

    return anyio.run(go), fake


def test_an_exchange_reads_through_the_server_and_is_scored():
    script = Script(
        [
            ("list_documents", {"folder_id": PATIENT}),
            ("get_item", {"document_id": DOC, "item_id": "obs-1"}),
        ],
        f"Asha Rao's haemoglobin was 10.4 g/dL ({LINE}).",
    )
    outcome, fake = exchange(script, HB)
    assert outcome.error is None and outcome.passed, outcome.score
    assert outcome.tool_calls == [
        {"name": "list_documents", "ok": True},
        {"name": "get_item", "ok": True},
    ]
    assert [a["tool"] for a in fake.audit] == ["list_documents", "get_item"]


def test_an_answer_citing_lines_it_never_read_fails():
    script = Script(
        [("list_items", {"document_id": DOC})], f"It was 10.4 (document:{DOC}#p1:7-8)."
    )
    outcome, _ = exchange(script, HB)
    assert not outcome.score.grounded and not outcome.passed


def test_an_mcp_answer_may_take_as_many_tokens_as_the_chats():
    from chat import engine

    seen = []

    class Once(Script):
        def __call__(self, messages, *, tools, max_tokens, model_role):
            seen.append(max_tokens)
            return super().__call__(
                messages, tools=tools, max_tokens=max_tokens, model_role=model_role
            )

    exchange(Once([], "The records hold no answer."), ABSENT)
    assert seen == [mcp_eval.MAX_TOKENS] == [engine.MAX_TOKENS] == [1024]


def test_a_model_that_never_answers_runs_out_of_turns():
    class Loop:
        def __call__(self, messages, **_):
            return llm.ToolTurn(
                "m", "primary", "", (llm.ToolCall("list_items", {"document_id": DOC}),)
            )

    outcome, fake = exchange(Loop(), HB)
    assert outcome.error == "too_many_turns" and not outcome.passed
    assert len(fake.audit) == mcp_eval.MAX_TURNS


def test_tool_arguments_sent_as_json_text_are_read():
    script = Script(
        [("get_item", json.dumps({"document_id": DOC, "item_id": "obs-1"}))],
        f"10.4 ({LINE})",
    )
    outcome, _ = exchange(script, HB)
    assert outcome.tool_calls == [{"name": "get_item", "ok": True}]


# -------------------------------------------------------------------
# The key's lines, found in the app's own text
# -------------------------------------------------------------------
ROWS = ["COMPLETE BLOOD COUNT", "| Haemoglobin | 10.4 L | g/dL |", "| MCV | 81 | fL |"]


@pytest.mark.parametrize(
    "lines,found",
    [
        (ROWS, (2, 2)),
        (["", "", *ROWS], (4, 4)),  # numbered otherwise
        ([r.replace("Haemoglobin", "Haemoglobln") for r in ROWS], (2, 2)),  # misread
        ([r.replace("10.4", "10.9") for r in ROWS], None),  # another value
        ([ROWS[0], ROWS[2]], None),  # not there
        ([*ROWS, ROWS[1]], None),  # there twice
    ],
)
def test_a_key_line_is_found_by_its_text(lines, found):
    quote = "| Haemoglobin | 10.4 | L | g/dL |"
    assert mcp_eval.find_lines(lines, quote, "10.4", 1) == found


class App:
    """The MCP server over the dataset's documents as another model read
    them: the keys' pages without their empty lines, so numbered otherwise."""

    def __init__(self, without=None):
        self.docs = {}
        for n, (doc_id, entry) in enumerate(keys.documents().items()):
            name = Path(entry["file"]).name
            if name == without:
                continue
            pages = {
                p.page: [t for t in p.lines if t.strip()]
                for p in keys.answer_key(doc_id).pages
            }
            self.docs[f"{n:08d}-0000-0000-0000-000000000000"] = (name, pages)

    async def call_tool(self, name, args):
        if name == "find_folders":
            result, cites = {"folders": [{"folder_id": "all"}]}, []
        elif name == "list_documents":
            cites = [f"document:{i}" for i in self.docs]
            result = {"documents": [
                {"document_id": i, "original_name": n, "duplicate_of": None}
                for i, (n, _) in self.docs.items()
            ]}  # fmt: skip
        else:
            assert name == "get_lines"
            page = self.docs[args["document_id"]][1][args["page"]]
            first, last = args["first"], min(args["last"], len(page))
            cite = f"document:{args['document_id']}#p{args['page']}:{first}-{last}"
            cites = [cite]
            result = {"page_lines": len(page), "cite": cite, "lines": [
                {"number": i, "text": page[i - 1]} for i in range(first, last + 1)
            ]}  # fmt: skip
        body = {"citations": cites, "result": result}
        text = SimpleNamespace(text=json.dumps(body))
        return SimpleNamespace(is_error=False, structured_content=body, content=[text])


def test_a_right_answer_to_every_value_question_passes():
    app = App()
    ids = {name: i for i, (name, _) in app.docs.items()}
    questions = [q for q in mcp_eval.build_questions() if q.kind == "value"]

    async def go():
        names, placed = await mcp_eval.place(app, questions)
        moved = 0
        for q in questions:
            first, last = placed[q.id].lines
            moved += placed[q.id].lines != q.lines
            at = {"document_id": ids[q.file], "page": q.page}
            # The model reads the lines and never lists the documents.
            script = [("get_lines", {**at, "first": first, "last": last})]
            answer = (
                f"In {q.file} it was {q.expected} "
                f"(document:{ids[q.file]}#p{q.page}:{first})."
            )
            turns = [script, answer]

            def chat(messages, *, tools, max_tokens, model_role, turns=turns):
                step = turns.pop(0)
                if isinstance(step, str):
                    return llm.ToolTurn("m", model_role, step, ())
                calls = tuple(llm.ToolCall(n, a) for n, a in step)
                return llm.ToolTurn("m", model_role, "", calls)

            done = await mcp_eval.ask(app, placed[q.id], [], "primary", chat, names)
            assert done.passed, (q.id, done.answer, done.score)
        assert moved  # or the test shows nothing

    anyio.run(go)


def test_a_run_whose_documents_are_not_all_there_never_starts():
    questions = mcp_eval.build_questions()
    q = next(q for q in questions if q.kind == "value")

    async def go():
        await mcp_eval.place(App(without=q.file), questions)

    with pytest.raises(mcp_eval.NotPlaced, match=re.escape(f"{q.id} ({q.file}")):
        anyio.run(go)


# -------------------------------------------------------------------
# The command line
# -------------------------------------------------------------------
def test_without_live_it_only_counts_the_questions(capsys):
    assert mcp_eval.main([], environ={"INTELLIDOCS_ENV": "dev"}) == 2
    assert "pass --live" in capsys.readouterr().out


@pytest.mark.parametrize("env", ["", "prod"])
def test_it_runs_only_in_development(env, capsys):
    assert mcp_eval.main(["--live"], environ={"INTELLIDOCS_ENV": env}) == 2
    assert "INTELLIDOCS_ENV=dev" in capsys.readouterr().err


def test_the_server_is_started_from_the_source_directory():
    params = mcp_eval.server_parameters({"INTELLIDOCS_ENV": "dev"})
    assert params.args == ["-m", "intellidocs_mcp"] and params.cwd.endswith("src")


# -------------------------------------------------------------------
# Checkpoints and resume
# -------------------------------------------------------------------
def test_an_outage_of_the_model_stops_the_run_instead_of_scoring():
    from evals import progress

    def down(messages, **_):
        raise llm.ModelsDownError("unreachable")

    with pytest.raises(Exception) as info:
        exchange(down, HB)
    assert isinstance(mcp_eval.stop_of(info.value), progress.RunStopped)
    assert mcp_eval.stop_of(ValueError("not one")) is None


class Gone(FakeApi):
    """An API that stops answering reads after the login."""

    def _read(self, path, params):
        raise httpx.ConnectError("refused")


class Failing(FakeApi):
    def _read(self, path, params):
        return httpx.Response(502)


@pytest.mark.parametrize("api", [Gone, Failing])
def test_an_outage_of_the_api_stops_the_run_instead_of_scoring(api):
    from evals import progress

    script = Script([("find_folders", {})], "The records hold no answer.")
    with pytest.raises(Exception) as info:
        exchange(script, ABSENT, api(flagged_record()))
    assert isinstance(mcp_eval.stop_of(info.value), progress.RunStopped)


def test_a_server_that_is_gone_stops_the_run():
    from evals import progress

    class NoServer:
        async def call_tool(self, name, arguments):
            raise anyio.ClosedResourceError

    with pytest.raises(progress.RunStopped, match="did not answer find_folders"):
        anyio.run(mcp_eval.call_tool, NoServer(), "find_folders", {})


def test_a_call_the_model_got_wrong_goes_back_to_it():
    other = "00000000-0000-4000-8000-000000000000"
    script = Script(
        [("get_item", {"document_id": other, "item_id": "obs-1"}), ("get_item", {})],
        "The records hold no answer.",
    )
    outcome, _ = exchange(script, ABSENT)
    assert [c["ok"] for c in outcome.tool_calls] == [False, False]
    assert outcome.passed


class Killed(BaseException):
    pass


def test_a_killed_mcp_run_resumes_from_the_next_question(
    model_client, monkeypatch, tmp_path, capsys
):
    model_client.digests[llm.PRIMARY_MODEL] = "sha256:abc"
    asked: list[str] = []
    kill_at = {"n": 1}

    async def fake_run_all(questions, role, on_unit=None, recordings=None, *rest):
        out = []
        for q in questions:
            if len(asked) == kill_at["n"]:
                raise Killed()
            asked.append(q.id)
            o = mcp_eval.Outcome(q.id, q.kind, "m", answer="x", seconds=1.0,
                                 score=mcp_eval.Score(cited=True))  # fmt: skip
            on_unit(q.id, o)
            out.append(o)
        return out

    monkeypatch.setattr(mcp_eval, "run_all", fake_run_all)
    env = {"INTELLIDOCS_ENV": "dev"}
    args = ["--live", "--split", "test", "--out", str(tmp_path / "out")]
    with pytest.raises(Killed):
        mcp_eval.main([*args, "--label", "m1"], environ=env)
    assert mcp_eval.main([*args, "--label", "m1"], environ=env) == 2  # exists
    kill_at["n"] = 10**6
    assert mcp_eval.main([*args, "--resume", "m1"], environ=env) == 0
    questions = mcp_eval.build_questions("test")
    assert asked == [q.id for q in questions]  # each asked once, in order
    saved = json.loads((tmp_path / "out" / "results.json").read_text("utf-8"))
    assert [o["question"] for o in saved["outcomes"]] == asked
    assert saved["outcomes"][0]["score"]["cited"] is True


def test_a_number_read_elsewhere_is_not_shown_by_the_lines_cited():
    other = f"document:{DOC}#p1:20"
    s = session(LINE)
    s.add({"citations": [other], "result": {"cite": other, "line": "MCV 81"}}, "MCV 81")
    said = f"Haemoglobin was 10.4 and MCV 81 ({LINE})."
    got = score(HB, said, s)
    assert not got.numbers and got.unknown_numbers == ["81"]
    assert not got.passed("value")
    both = f"Haemoglobin was 10.4 ({LINE}) and MCV 81 ({other})."
    assert score(HB, both, s).numbers
    # A citation of the whole document shows none of its numbers.
    whole = f"Haemoglobin was 10.4 ({LINE}); MCV 81 (document:{DOC})."
    assert not score(HB, whole, s).numbers


# -------------------------------------------------------------------
# A kept run, scored again with no model
# -------------------------------------------------------------------
def _kept_run(tmp_path, wrong: str | None = None):
    """Every value question answered right through the App (one wrongly when
    `wrong` names it) and every absent one abstained, kept as a run keeps it."""
    app = App()
    ids = {name: i for i, (name, _) in app.docs.items()}
    questions = mcp_eval.build_questions("test")

    async def go():
        names, placed = await mcp_eval.place(app, questions)
        outcomes = []
        for q in questions:
            if q.kind == "value":
                first, _ = placed[q.id].lines
                at = {"document_id": ids[q.file], "page": q.page}
                value = "999.9" if q.id == wrong else q.expected
                turns = [
                    [("get_lines", {**at, "first": first, "last": first})],
                    f"It was {value} (document:{ids[q.file]}#p{q.page}:{first}).",
                ]
            else:
                turns = ["The records hold no answer."]

            def chat(messages, *, tools, max_tokens, model_role, turns=turns):
                step = turns.pop(0)
                if isinstance(step, str):
                    return llm.ToolTurn("m", model_role, step, ())
                calls = tuple(llm.ToolCall(n, a) for n, a in step)
                return llm.ToolTurn("m", model_role, "", calls)

            outcomes.append(
                await mcp_eval.ask(app, placed[q.id], [], "primary", chat, names)
            )
        return outcomes

    outcomes = anyio.run(go)
    payload = {
        "model": "m",
        "split": "test",
        "outcomes": [mcp_eval.asdict(o) for o in outcomes],
    }
    mcp_eval.write_results(tmp_path, payload, mcp_eval.report(outcomes))
    return outcomes


def test_a_kept_run_rescores_to_the_same_result(tmp_path, capsys):
    q = next(q for q in mcp_eval.build_questions("test") if q.kind == "value")
    outcomes = _kept_run(tmp_path, wrong=q.id)
    assert [o.question for o in outcomes if not o.passed] == [q.id]
    kept = json.loads((tmp_path / "results.json").read_text("utf-8"))
    first = next(o for o in kept["outcomes"] if o["kind"] == "value")
    call = first["exchange"]["calls"][0]
    assert call["name"] == "get_lines" and call["ok"] and call["structured"]
    assert call["text"] and call["arguments"]["page"] == q.page
    assert "--rescore" in (tmp_path / "report.md").read_text("utf-8")

    again, changed = mcp_eval.rescore(tmp_path)
    assert changed == []
    assert [(o.passed, o.score) for o in again] == [
        (o.passed, o.score) for o in outcomes
    ]
    out = tmp_path / "again"
    assert mcp_eval.main(["--rescore", str(tmp_path), "--out", str(out)]) == 0
    assert f"all {len(outcomes)} questions scored as kept" in capsys.readouterr().out
    assert (out / "results.json").exists() and (out / "report.md").exists()


def test_a_rescore_names_each_question_now_judged_otherwise(tmp_path, capsys):
    _kept_run(tmp_path)
    kept = json.loads((tmp_path / "results.json").read_text("utf-8"))
    changed = next(o for o in kept["outcomes"] if o["kind"] == "value")
    changed["answer"] = changed["answer"].replace("(document:", "(see document:x ")
    (tmp_path / "results.json").write_text(json.dumps(kept), encoding="utf-8")
    _, ids = mcp_eval.rescore(tmp_path)
    assert ids == [changed["question"]]
    out = tmp_path / "again"
    assert mcp_eval.main(["--rescore", str(tmp_path), "--out", str(out)]) == 1
    assert changed["question"] in capsys.readouterr().out


def test_a_run_that_kept_no_exchanges_is_not_rescored(tmp_path, capsys):
    o = mcp_eval.Outcome("q", "absent", "m")
    payload = {"model": "m", "outcomes": [{**mcp_eval.asdict(o), "exchange": None}]}
    (tmp_path / "results.json").write_text(json.dumps(payload), encoding="utf-8")
    assert mcp_eval.main(["--rescore", str(tmp_path)]) == 2
    assert "kept no exchanges" in capsys.readouterr().err


# -------------------------------------------------------------------
# The client passes the server's instructions, as real MCP clients do
# -------------------------------------------------------------------
class Recording(Script):
    """A Script that keeps every message list it was sent."""

    def __init__(self, calls, answer):
        super().__init__(calls, answer)
        self.sent = []

    def __call__(self, messages, **kw):
        self.sent.append([dict(m) for m in messages])
        return super().__call__(messages, **kw)


def test_the_client_sends_the_servers_instructions_after_the_evals_prompt():
    from intellidocs_mcp import tools as mcp_tools

    script = Recording([("list_documents", {"folder_id": PATIENT})], "x")
    client = ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(FakeApi(flagged_record()).handler),
    )

    async def go():
        async with Client(mcp_server.build_server(client)) as c:
            specs = mcp_eval.tool_specs(await c.list_tools())
            return c.instructions, await mcp_eval.ask(
                c, HB, specs, "primary", chat=script, instructions=c.instructions
            )

    instructions, outcome = anyio.run(go)
    assert instructions == mcp_tools.INSTRUCTIONS
    system = script.sent[0][0]
    assert system["role"] == "system"
    assert system["content"] == mcp_eval.SYSTEM + "\n\n" + instructions
    assert all(m[0] == system for m in script.sent)
    assert outcome.exchange["instructions"] == instructions


def test_without_server_instructions_the_evals_prompt_is_sent_alone():
    assert mcp_eval.system_with("S", None) == "S"
    assert mcp_eval.system_with("S", "") == "S"
    assert mcp_eval.system_with("S", "I") == "S\n\nI"


def test_run_all_reads_the_instructions_from_the_initialize_result(monkeypatch):
    import mcp

    class FakeClient:
        instructions = "the server's rules"

        def __init__(self, params):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def list_tools(self):
            return SimpleNamespace(tools=[])

    seen = []

    async def fake_place(client, questions):
        return {}, {q.id: q for q in questions}

    async def fake_ask(client, q, specs, role, names=None, instructions=None):
        seen.append(instructions)
        return mcp_eval.Outcome(q.id, q.kind, "m", answer="x")

    monkeypatch.setattr(mcp, "Client", FakeClient)
    monkeypatch.setattr(mcp_eval, "place", fake_place)
    monkeypatch.setattr(mcp_eval, "ask", fake_ask)
    monkeypatch.setattr(mcp_eval, "tool_specs", lambda listed: [])
    anyio.run(mcp_eval.run_all, [HB, ABSENT], "primary")
    assert seen == ["the server's rules"] * 2


def test_the_kept_instructions_are_the_runs_when_every_exchange_holds_them():
    assert mcp_eval.kept_instructions([{"instructions": "I"}] * 3) == "I"
    assert mcp_eval.kept_instructions([{"instructions": "I"}, {}]) is None
    assert mcp_eval.kept_instructions([{"calls": []}, None]) is None


@pytest.mark.parametrize(
    "pack, kept",
    [
        ("medical", "evals/reports/2026-12-12-medical-mcp-3"),
        ("finance", "evals/finance/reports/2026-12-12-finance-mcp-3"),
    ],
)
def test_a_run_kept_before_the_instructions_were_kept_still_rescores(pack, kept):
    from evals import finance_mcp_eval

    directory = Path(__file__).resolve().parents[1] / kept
    data = mcp_eval.load_kept(directory)
    assert "server_instructions" not in data
    rescore = mcp_eval.rescore if pack == "medical" else finance_mcp_eval.rescore
    outcomes, _ = rescore(directory)
    assert len(outcomes) == len(data["outcomes"])


# -------------------------------------------------------------------
# Recordings: each question's model replies, reused on the next live run
# -------------------------------------------------------------------
NO_ANSWER = "The records hold no answer."


def asking():
    async def go():
        turn = llm.chat_with_tools(
            [{"role": "user", "content": "q"}], tools=[], max_tokens=64
        )
        return turn.content

    return go()


def test_a_questions_replies_are_recorded_and_reused_on_the_next_live_run(
    model_client, tmp_path
):
    model = llm.PRIMARY_MODEL
    model_client.digests[model] = "sha256:abc"
    path = tmp_path / "mcp" / "q.json"

    def run(fresh=False):
        recordings = LiveRecordings(
            llm._client, fresh=fresh, expect_digests={model: "sha256:abc"}
        )
        return anyio.run(mcp_eval.recorded, asking, recordings, path)

    model_client.replies[model] = [NO_ANSWER]
    live = llm._client
    assert run() == (NO_ANSWER, {"live": 1, "reused": 0})
    assert path.exists() and llm._client is live
    asked = len(model_client.calls)
    assert run() == (NO_ANSWER, {"live": 0, "reused": 1})
    assert len(model_client.calls) == asked
    model_client.replies[model] = [NO_ANSWER]
    assert run(fresh=True) == (NO_ANSWER, {"live": 1, "reused": 0})
    model_client.replies[model] = [NO_ANSWER]
    assert anyio.run(mcp_eval.recorded, asking, None, path) == (NO_ANSWER, None)


def test_a_question_that_stops_the_run_records_nothing(model_client, tmp_path):
    from evals import progress

    path = tmp_path / "mcp" / "q.json"
    recordings = LiveRecordings(llm._client)

    async def stopped():
        raise progress.RunStopped("the API could not be read")

    live = llm._client
    with pytest.raises(progress.RunStopped):
        anyio.run(mcp_eval.recorded, stopped, recordings, path)
    assert not path.exists() and llm._client is live


def test_run_all_records_each_question_at_its_cassette(monkeypatch, tmp_path):
    import mcp

    class FakeClient:
        instructions = None

        def __init__(self, params):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def list_tools(self):
            return SimpleNamespace(tools=[])

    async def fake_place(client, questions):
        return {}, {q.id: q for q in questions}

    async def fake_ask(client, q, specs, role, names=None, instructions=None):
        return mcp_eval.Outcome(q.id, q.kind, "m", answer="x")

    monkeypatch.setattr(mcp, "Client", FakeClient)
    monkeypatch.setattr(mcp_eval, "place", fake_place)
    monkeypatch.setattr(mcp_eval, "ask", fake_ask)
    monkeypatch.setattr(mcp_eval, "tool_specs", lambda listed: [])
    kept = {}
    outcomes = anyio.run(
        mcp_eval.run_all, [HB, ABSENT], "primary",
        lambda qid, o: kept.setdefault(qid, o), LiveRecordings(llm._client), tmp_path,
    )  # fmt: skip
    assert [o.model_calls for o in outcomes] == [{"live": 0, "reused": 0}] * 2
    assert list(kept) == [HB.id, ABSENT.id]
    for q in (HB, ABSENT):
        assert mcp_eval.cassette_path(
            llm.PRIMARY_MODEL, q.id, tmp_path, mcp_eval.STAGE
        ).exists()


def test_the_report_gives_the_runs_model_calls():
    assert mcp_eval.with_calls("T", None, False) == "T"
    said = mcp_eval.with_calls("T", {"live": 2, "reused": 3}, False)
    assert said.startswith("T\n\n") and "2 live, 3 reused" in said
    assert "a cold pass" in mcp_eval.with_calls("T", {"live": 5, "reused": 0}, True)
