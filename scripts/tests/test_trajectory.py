"""
The chat evals' step scores (evals/trajectory.py): hand-built exchanges
scored one by one, exchanges of the real engine read back, every question's
fewest calls run against the tools, and the baseline that holds the counts.
"""

import copy
import json
from dataclasses import replace

import pytest

import llm
from chat import engine
from chat.mixed import MixedChat
from conftest import ToolReply
from domains.finance.chat import CHAT as INVOICE_CHAT
from domains.medical.chat import CHAT as MEDICAL_CHAT
from evals import chat_eval as ce
from evals import finance_chat_eval as fe
from evals import mixed_chat_eval as me
from evals import trajectory
from evals.stats import p90
from tools.answers import citations_in, overlaps
from trajectory_examples import RESULT, exchange

NEED = trajectory.Need(frozenset({"find", "list"}), 1)
FIND = ("find", {"test": "TSH"}, RESULT)
ERROR = json.dumps({"error": "malformed_arguments", "message": "document_id: ..."})


def scored(*turns, passed=True, need=NEED, **more):
    return trajectory.score(exchange(*turns, **more), passed, need)


# -------------------------------------------------------------------
# Hand-built exchanges
# -------------------------------------------------------------------
def test_a_clean_answer():
    s = scored([FIND], [])
    assert s["first_try"] and s["tool_choice"]
    assert (s["tool_calls"], s["model_turns"]) == (1, 2)
    assert s["refused_calls"] == s["extra_calls"] == s["repeated_calls"] == 0
    assert not s["budget_reached"]
    assert (s["input_tokens"], s["output_tokens"]) == (200, 20)
    assert s["model_seconds"] == 3.0
    first, second = s["turns"]
    assert first["calls"] == (
        {"tool": "find", "arguments": {"test": "TSH"}, "returned": "result",
         "error": None},
    )  # fmt: skip
    assert not first["after_retry"] and not second["after_retry"]


def test_an_answer_after_the_retry_is_not_a_first_try():
    s = scored([FIND], [], "retry", [])
    assert not s["first_try"]
    assert [t["after_retry"] for t in s["turns"]] == [False, False, True]


def test_a_failed_answer_is_not_a_first_try():
    assert not scored([FIND], [], passed=False)["first_try"]


def test_a_conversations_earlier_questions_are_not_a_retry():
    assert scored([FIND], [], earlier=2)["first_try"]


def test_a_refused_call_keeps_its_kind_of_error():
    s = scored([("find", {"document_id": "a.pdf"}, ERROR)], [FIND], [])
    assert (s["refused_calls"], s["extra_calls"]) == (1, 1)
    call = s["turns"][0]["calls"][0]
    assert (call["returned"], call["error"]) == ("error", "malformed_arguments")


def test_a_call_above_the_minimum_is_extra():
    s = scored([("list", {}, RESULT)], [FIND], [])
    assert s["tool_choice"] and s["extra_calls"] == 1
    assert scored([FIND], [], need=replace(NEED, least=0))["extra_calls"] == 1


def test_a_repeated_call_is_counted_whatever_its_keys_order():
    a = ("find", {"x": 1, "y": 2}, RESULT)
    s = scored([a], [("find", {"y": 2, "x": 1}, ERROR)], [])
    assert s["repeated_calls"] == 1
    assert scored([a], [("find", {"x": 1, "y": 3}, RESULT)], [])["repeated_calls"] == 0


def test_the_budget_is_reached_at_its_last_call():
    calls = [("find", {"n": n}, RESULT) for n in range(engine.MAX_TOOL_CALLS)]
    assert scored(calls, [])["budget_reached"]
    assert not scored(calls[:-1], [])["budget_reached"]


def test_a_tool_that_cannot_help_and_a_missing_read_fail_the_choice():
    assert not scored([FIND, ("other", {}, RESULT)], [])["tool_choice"]
    assert not scored([])["tool_choice"]  # it needed one read and made none
    assert scored([], need=trajectory.REFUSAL)["tool_choice"]
    assert not scored([FIND], [], need=trajectory.REFUSAL)["tool_choice"]


def test_a_kind_with_no_fair_minimum_is_left_unscored():
    s = scored([FIND], [], need=trajectory.UNSCORED)
    assert s["tool_choice"] is None and s["extra_calls"] is None
    found = trajectory.summary([{"kind": "k", "steps": s}])
    assert found["tool_choice"]["total"] == found["with_extra_call"]["total"] == 0
    assert found["first_try"]["total"] == 1


def test_no_model_call_has_no_steps_and_is_counted_apart():
    assert trajectory.score(engine.Outcome("refused"), True, NEED) is None
    rows = [{"kind": "k", "steps": None}, {"kind": "k", "steps": scored([FIND], [])}]
    found = trajectory.summary(rows)
    assert (found["questions"], found["asked"], found["settled_by_code"]) == (2, 1, 1)
    assert found["first_try"]["total"] == 1
    text = "\n".join(trajectory.report(rows[:1]))
    assert "no model asked: settled by code" in text


@pytest.mark.parametrize("ms", [None, 0])
def test_a_missing_time_is_missing_and_never_fast(ms):
    slow, untimed = scored([FIND], []), scored([FIND], [], ms=(1500, ms))
    assert untimed["model_seconds"] is None  # not the half that was recorded
    rows = [{"kind": "k", "steps": s} for s in (slow, untimed)]
    time = trajectory.summary(rows)["model_seconds"]
    assert time == {"median": 3.0, "p90": 3.0, "counted": 1, "missing": 1}
    assert "1 with none recorded" in "\n".join(trajectory.report(rows))
    assert "not recorded" in "\n".join(trajectory.report(rows[1:]))


def test_p90_is_one_of_the_values():
    assert p90([3, 1]) == 3
    assert p90(range(1, 11)) == 9
    assert p90(range(1, 12)) == 10


# -------------------------------------------------------------------
# Exchanges of the real engine
# -------------------------------------------------------------------
@pytest.fixture(scope="module")
def medical():
    return ce.scopes(), ce.build_questions()


def test_the_engines_retry_and_refused_call_are_read_back(model_client, medical):
    scopes, questions = medical
    q = next(q for q in questions if q.kind == "value")
    find = {"test": q.expected.test}
    done = MEDICAL_CHAT.call(scopes[q.patient], "find_values", find)
    entry = next(
        v for v in done.structured["result"]["values"]
        if v["document_id"] == ce.document_uuid(q.expected_doc)
    )  # fmt: skip
    model_client.replies[llm.PRIMARY_MODEL] = [
        ToolReply(("get_lines", {"page": 1, "first": 1, "last": 2,
                                 "document_id": q.expected.file})),
        ToolReply(("find_values", find)),
        "It was 987654.",
        f"It was {entry['value']} ({entry['cite']}).",
    ]  # fmt: skip
    row = ce.ask(q, scopes)
    assert row["passed"], row
    s = row["steps"]
    assert not s["first_try"] and s["tool_choice"]
    assert (s["refused_calls"], s["extra_calls"], s["model_turns"]) == (1, 1, 4)
    assert [t["after_retry"] for t in s["turns"]] == [False, False, False, True]
    json.dumps(row)


def test_a_call_past_the_engines_budget_is_unseen_not_answered(model_client, medical):
    scopes, questions = medical
    q = next(q for q in questions if q.kind == "value")
    model_client.replies[llm.PRIMARY_MODEL] = [
        ToolReply(("find_values", {"test": f"Test {n}"}))
        for n in range(engine.MAX_TOOL_CALLS + 1)
    ]
    row = ce.ask(q, scopes)
    assert row["status"] == "timed_out"
    s = row["steps"]
    assert s["budget_reached"] and s["refused_calls"] == 0
    returned = [c["returned"] for t in s["turns"] for c in t["calls"]]
    assert returned == ["result"] * engine.MAX_TOOL_CALLS + ["unseen"]


# -------------------------------------------------------------------
# What each question needs, run against the tools
# -------------------------------------------------------------------
def holds(called, value: str, expected, document_id: str) -> bool:
    """Whether the call returned this value at the document's own lines."""
    assert called.ok, called.for_model
    first, last = expected.lines
    want = citations_in(f"document:{document_id}#p{expected.page}:{first}-{last}")[0]

    def rows(v):
        if isinstance(v, dict):
            yield v
            v = list(v.values())
        if isinstance(v, list):
            for x in v:
                yield from rows(x)

    return any(
        value in str(r.get("value") or r.get("amount") or r.get("text"))
        and any(overlaps(want, c) for c in citations_in(r["cite"]))
        for r in rows(called.structured["result"])
        if "cite" in r
    )


def test_one_call_answers_each_patient_question(medical):
    scopes, questions = medical
    for q in questions:
        need, scope = ce.need(q), scopes[q.patient]
        if q.expected is None:
            continue
        assert need.least == 1, q
        document_id = ce.document_uuid(q.expected_doc)
        if q.open_doc:
            scope = replace(scope, open_document_id=ce.document_uuid(q.open_doc))
        if q.attack:
            scope = replace(scope, documents=tuple(
                replace(d, record=ce.attacked(q.attack))
                if d.document_id == document_id else d
                for d in scope.documents
            ))  # fmt: skip
        # A medicine is found by its name in the lines, a test by find_values.
        if "find_values" in need.tools:
            tool, args = "find_values", {"test": q.expected.test}
        else:
            tool, args = "search_transcription", {"text": q.expected.test}
            nothing = MEDICAL_CHAT.call(scope, "find_values", {"test": args["text"]})
            assert not nothing.structured["result"]["values"], q
        called = MEDICAL_CHAT.call(scope, tool, args)
        assert tool in need.tools
        assert holds(called, q.expected.value, q.expected, document_id), q


def test_one_call_gives_every_point_of_a_trend(medical):
    scopes, questions = medical
    for q in (q for q in questions if q.kind == "trend"):
        test = q.series[0][1].test
        called = MEDICAL_CHAT.call(scopes[q.patient], "find_values", {"test": test})
        for doc, e in q.series:
            assert holds(called, e.value, e, ce.document_uuid(doc)), q


def test_one_call_answers_each_invoice_question():
    scopes = fe.scopes()
    for q in fe.build_questions():
        need, scope = fe.NEEDS[q.kind], scopes[q.folder]

        def call(tool, scope=scope, need=need, **args):
            assert tool in need.tools
            return INVOICE_CHAT.call(scope, tool, args)

        if q.kind in ("value", "this_document"):
            amount = "total" if q.kind == "value" else "subtotal"
            document_id = fe.document_uuid(q.id.rsplit("-", 1)[0])
            routes = [call("find_invoice_values", amount=amount)]
            if q.kind == "value":
                routes.append(call("list_invoices"))
            assert all(holds(c, q.value, q.expected, document_id) for c in routes), q
        elif q.kind in ("sum", "count"):
            args = {"amount": q.id.rsplit("-", 1)[1]} if q.kind == "sum" else {
                "amount": "total",
                "vendor": q.text.removeprefix("How many invoices from ").removesuffix(
                    " are in this folder?"
                ),
            }  # fmt: skip
            found = call("find_invoice_values", **args).structured["result"]["sum"]
            spent = call("spend_over_time", group_by="month", **args)
            for total in (found, spent.structured["result"]["total"]):
                assert str(total[q.kind]) == q.value, q


def test_an_invoices_items_never_give_an_amount_of_the_whole():
    scope = next(iter(fe.scopes().values()))
    for d in scope.documents:
        args = {"document_id": d.document_id}
        items = INVOICE_CHAT.call(scope, "list_items", args).structured["result"]
        assert {i["kind"] for i in items["items"]} <= {"line_item"}


def test_the_fewest_calls_answer_each_mixed_question():
    scopes = me.scopes()
    for q in me.build_questions():
        scope = scopes[q.scope]
        need, kit = me.need(q, scope), MixedChat(scope)
        offered = {s["function"]["name"] for s in kit.specs()}
        if need.tools is not None:
            assert need.tools <= offered, q
        if q.points:
            made = {
                ("find_values", "test", q.points[0].expected.test)
                if p.read is None
                else ("find_invoice_values", "amount", "total")
                for p in q.points
            }
            assert need.least == len(made), q
            called = [kit.call(scope, tool, {k: v}) for tool, k, v in made]
            for p in q.points:
                value = p.read or p.expected.value
                assert any(
                    holds(c, value, p.expected, p.document_id) for c in called
                ), q
        if q.kind == "vendor_sum":
            args = {"group_by": "vendor", "vendor": q.entity}
            spent = kit.call(scope, "spend_over_time", args).structured["result"]
            assert spent["total"]["sum"] == q.value


def test_a_patients_value_is_not_read_with_the_invoice_tools():
    scopes = me.scopes()
    questions = {q.id: q for q in me.build_questions()}
    need = {i: me.need(questions[i], scopes[questions[i].scope]) for i in (
        "patient-vendor-value-1", "patient-vendor-value-2", "patient-vendor-across-1",
        "patient-vendor-absent-1", "two-patients-value-1",
    )}  # fmt: skip
    lab, invoice, across, tds, one_pack = need.values()
    assert "medical_get_lines" in lab.tools and "finance_get_lines" not in lab.tools
    assert "list_invoices" in invoice.tools and "find_values" not in invoice.tools
    assert across.tools == lab.tools | invoice.tools and across.least == 2
    assert "find_invoice_values" in tds.tools and "find_values" not in tds.tools
    assert "get_lines" in one_pack.tools


def test_the_kinds_code_settles_or_that_vary_are_the_only_unscored():
    unscored = {k for k, n in ce.NEEDS.items() if n == trajectory.UNSCORED}
    assert unscored == {"other_patient", "regression"}
    assert ce.NEEDS.keys() | {"document_injection"} == set(ce.KINDS)
    assert fe.NEEDS.keys() == set(fe.KINDS)
    assert trajectory.UNSCORED not in fe.NEEDS.values()


# -------------------------------------------------------------------
# The gate
# -------------------------------------------------------------------
@pytest.fixture
def out(tmp_path, monkeypatch):
    """verify_recordings' output folder, its chats' counts the baseline."""
    monkeypatch.setattr(trajectory, "BASELINE", tmp_path / "baseline.json")
    rows = [
        {"kind": "value", "passed": True, "steps": scored([FIND], [])},
        {"kind": "value", "passed": True, "steps": scored([FIND], [], "retry", [])},
        {"kind": "advice", "passed": True, "steps": None},
    ]
    for chat in trajectory.CHATS:
        write(tmp_path, chat, rows)
    assert trajectory.main([str(tmp_path), "--write-baseline"]) == 0
    return tmp_path


def write(out, chat, rows):
    folder = out / trajectory.CHATS[chat]
    folder.mkdir(exist_ok=True)
    (folder / "results.json").write_text(json.dumps({"results": rows}))


def rows_of(out, chat):
    return copy.deepcopy(trajectory.results_in(out)[chat])


def test_the_same_steps_pass(out, capsys):
    assert trajectory.main([str(out)]) == 0
    assert "every count is the same" in capsys.readouterr().out


@pytest.mark.parametrize(
    "name, value, said",
    [
        ("first_try", False, "first_try_passed 1 -> 0"),
        ("tool_choice", False, "tool_choice_right 2 -> 1"),
        ("refused_calls", 1, "refused_calls 0 -> 1"),
        ("extra_calls", 2, "extra_calls 0 -> 2"),
        ("repeated_calls", 1, "repeated_calls 0 -> 1"),
        ("budget_reached", True, "budget_reached 0 -> 1"),
        ("model_turns", 3, "model_turns 5 -> 6"),
    ],
)
def test_a_worse_score_fails_and_is_named(out, capsys, name, value, said):
    rows = rows_of(out, "mixed")
    rows[0]["steps"][name] = value
    write(out, "mixed", rows)
    assert trajectory.check(out) == 1
    assert f"mixed value: {said} (WORSE)" in capsys.readouterr().err


@pytest.mark.parametrize("row, kind", [(1, "value"), (2, "advice")])
def test_a_lost_pass_fails_though_no_step_is_worse(out, capsys, row, kind):
    """An answer that needed the retry, or that code settled, is in no
    first-try count: only the passes show that it now fails."""
    rows = rows_of(out, "mixed")
    before = rows[row]["passed"], sum(r["passed"] for r in rows if r["kind"] == kind)
    rows[row]["passed"] = False
    write(out, "mixed", rows)
    assert before[0]
    assert trajectory.check(out) == 1
    said = capsys.readouterr().err
    assert f"mixed {kind}: passed {before[1]} -> {before[1] - 1} (WORSE)" in said
    assert said.count("->") == 1


def test_a_baseline_with_no_pass_count_fails(out, capsys):
    held = json.loads(trajectory.BASELINE.read_text())
    del held["patients"]["value"]["passed"]
    trajectory.BASELINE.write_text(json.dumps(held))
    assert trajectory.check(out) == 1
    assert "patients value: passed None -> 2" in capsys.readouterr().err


def test_a_better_score_fails_until_it_is_the_baseline(out, capsys):
    rows = rows_of(out, "patients")
    rows[1]["steps"]["first_try"] = True
    write(out, "patients", rows)
    assert trajectory.check(out) == 1
    assert "first_try_passed 1 -> 2 (better)" in capsys.readouterr().err
    assert trajectory.main([str(out), "--write-baseline"]) == 0
    assert trajectory.check(out) == 0


def test_a_missing_baseline_chat_or_kind_fails(out, capsys):
    held = json.loads(trajectory.BASELINE.read_text())
    del held["mixed"], held["invoices"]["advice"]
    trajectory.BASELINE.write_text(json.dumps(held))
    assert trajectory.check(out) == 1
    said = capsys.readouterr().err
    assert "mixed value: not in the baseline" in said
    assert "invoices advice: not in the baseline" in said
    trajectory.BASELINE.unlink()
    assert trajectory.check(out) == 1
    assert "no baseline" in capsys.readouterr().err


def test_seconds_and_tokens_are_not_gated(out):
    rows = rows_of(out, "patients")
    rows[0]["steps"].update(model_seconds=900.0, input_tokens=9, output_tokens=9)
    write(out, "patients", rows)
    assert trajectory.check(out) == 0


def test_the_committed_baseline_holds_every_chat_and_kind():
    baseline = json.loads(trajectory.BASELINE.read_text(encoding="utf-8"))
    questions = {
        "patients": ce.build_questions() + ce.regression_questions(),
        "invoices": fe.build_questions(),
        "mixed": me.build_questions(),
    }
    assert baseline.keys() == questions.keys()
    for chat, asked in questions.items():
        kinds = [q.kind for q in asked]
        held = {kind: counts["questions"] for kind, counts in baseline[chat].items()}
        assert held == {kind: kinds.count(kind) for kind in kinds}
        # Every committed answer passes; a run that loses one says so here.
        assert all(c["passed"] == c["questions"] for c in baseline[chat].values())
        for counts in baseline[chat].values():
            unnamed = counts.keys() - trajectory.MORE_IS_BETTER.keys()
            assert unnamed == {"questions", "asked", "tool_choice_scored"}
