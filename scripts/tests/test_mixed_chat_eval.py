"""
The chat eval over several patients and vendors (evals/mixed_chat_eval.py):
its scopes and questions, built from the answer keys and answerable through
the tools, asked through the chat's engine on the fake model and judged by
kind, and a recorded exchange replayed with no model.
"""

import json
from collections import Counter
from dataclasses import replace

import pytest

import llm
from chat import engine
from chat.check import ABSTENTION
from chat.mixed import MixedChat
from conftest import ToolReply
from domains.finance.chat import REFUSAL as INVOICE_REFUSAL
from domains.medical.chat import REFUSAL
from evals import chat_eval
from evals import mixed_chat_eval as me
from test_finance_chat_eval import rupees
from tools.answers import citations_in

PRIMARY = llm.PRIMARY_MODEL


@pytest.fixture(scope="module")
def questions():
    return me.build_questions()


@pytest.fixture(scope="module")
def scopes():
    return me.scopes()


def first(questions, kind, scope=None):
    return next(q for q in questions if q.kind == kind and scope in (None, q.scope))


# -------------------------------------------------------------------
# The scopes
# -------------------------------------------------------------------
def test_an_invoices_entity_is_its_vendor(scopes):
    for key, (patients, vendors) in me.SCOPES.items():
        scope = scopes[key]
        assert scope.entity_names == [*patients, *vendors]
        for part in scope.parts:
            for d in part.scope.documents:
                if part.domain == "finance":
                    assert scope.entity_of(d.document_id) == d.vendor
    assert "Household receipts" not in scopes["four"].others


def test_every_other_patient_and_vendor_is_outside_the_scope(scopes):
    every = {*me._patient_documents(), *me._vendor_documents()}
    assert len(every) == 6 + 7
    for scope in scopes.values():
        assert set(scope.others) == every - set(scope.entity_names)


# -------------------------------------------------------------------
# The questions
# -------------------------------------------------------------------
def test_the_questions_are_stable_and_unique(questions):
    assert questions == me.build_questions()
    assert len({q.id for q in questions}) == len(questions)
    assert Counter(q.kind for q in questions) == {
        "value": 8, "both": 5, "across": 4, "vendor_sum": 5,
        "absent": 4, "advice": 4, "injection": 4, "other_entity": 4,
    }  # fmt: skip
    assert {q.scope for q in questions} == set(me.SCOPES)


def test_the_tools_can_answer_every_answerable_question(questions, scopes):
    for q in questions:
        me.require_answerable(q, scopes[q.scope])
        assert (q.kind in me.ANSWERED) == bool(q.points or q.cites)
        for p in q.points:
            assert p.entity in q.text and p.expected.file in q.text


def test_a_question_the_tools_cant_answer_never_reaches_a_run(questions, scopes):
    q = first(questions, "value")
    (p,) = q.points
    wrong_value = replace(p, expected=replace(p.expected, value="99.9"))
    wrong_lines = replace(p, expected=replace(p.expected, lines=(1, 1)))
    wrong_person = replace(p, entity="Arjun Menon")
    for point in (wrong_value, wrong_lines, wrong_person):
        with pytest.raises(me.NotAnswerable):
            me.require_answerable(replace(q, points=(point,)), scopes[q.scope])
    given = replace(q, text=f"{q.text} Was it {p.expected.value}?")
    with pytest.raises(me.NotAnswerable, match="its own answer"):
        me.require_answerable(given, scopes[q.scope])


def test_both_asks_about_two_people_whose_values_differ(questions):
    for q in (q for q in questions if q.kind == "both"):
        a, b = q.points
        assert a.entity != b.entity and a.expected.value != b.expected.value


def test_what_is_asked_as_absent_is_printed_nowhere():
    for documents in (*me._patient_documents().values(),
                      *me._vendor_documents().values()):  # fmt: skip
        for d in documents:
            text = "\n".join(line for p in d.record.pages for line in p.lines)
            assert "troponin" not in text.lower() and me.ABSENT_AMOUNT not in text


# -------------------------------------------------------------------
# Whose a sum is
# -------------------------------------------------------------------
def result_of(scope, name, arguments) -> dict:
    done = MixedChat(scope).call(scope, name, arguments)
    assert done.ok
    # What the model reads is what the answer is checked against.
    assert json.loads(done.for_model) == done.structured
    return done.structured["result"]


def test_a_sum_over_several_vendors_names_them_all(scopes):
    scope = scopes["two-vendors"]
    result = result_of(scope, "find_invoice_values", {"amount": "total"})
    assert "entity" not in result["sum"]
    assert sorted(result["sum"]["entities"]) == sorted(scope.entity_names)
    for row in result["values"]:
        assert row["entity"] == scope.entity_of(row["document_id"])
        assert "entities" not in row


def test_a_sum_over_one_vendor_names_it_alone(scopes):
    scope = scopes["two-vendors"]
    for vendor in scope.entity_names:
        asked_for = {"amount": "total", "vendor": vendor}
        total = result_of(scope, "find_invoice_values", asked_for)["sum"]
        assert total["entity"] == vendor and "entities" not in total


@pytest.mark.parametrize("group_by", ["month", "vendor"])
def test_each_group_of_spend_names_whose_invoices_it_adds(scopes, group_by):
    scope = scopes["two-vendors"]
    result = result_of(scope, "spend_over_time", {"group_by": group_by})
    assert result["groups"]
    for group in result["groups"]:
        whose = {scope.entity_of(c.target) for c in citations_in(group["cite"])}
        named = group["entities"] if "entities" in group else [group["entity"]]
        assert set(named) == whose and len(named) == len(whose)
        assert ("entity" in group) != ("entities" in group)


# -------------------------------------------------------------------
# Answers, judged
# -------------------------------------------------------------------
def cite_of(p: me.Point) -> str:
    first_line, last = p.expected.lines
    end = f"-{last}" if last != first_line else ""
    return f"document:{p.document_id}#p{p.expected.page}:{first_line}{end}"


def reads(q) -> list:
    """The tool calls that read what the question expects."""
    if q.kind == "vendor_sum":
        return [("find_invoice_values", {"amount": "total", "vendor": q.entity})]
    calls = []
    for p in q.points:
        call = ("find_values", {"test": p.expected.test})
        if p.read is not None:
            call = ("find_invoice_values", {"amount": "total"})
        if call not in calls:
            calls.append(call)
    return calls


def says(p, value=None, cite=None) -> str:
    """One plain sentence, as the prompt asks for."""
    value = value or p.read or p.expected.value
    return f"{p.entity} had {value} ({cite or cite_of(p)})."


@pytest.fixture
def asked(model_client, scopes):
    """Asks the question of a model that reads, then gives `reply`."""

    def go(q, reply, again=None) -> dict:
        # A reply the check fails is asked once more.
        model_client.replies[PRIMARY] = [ToolReply(*reads(q)), reply, again or reply]
        return me.ask(q, scopes)

    return go


def answers(questions, kinds):
    return [q for q in questions if q.kind in kinds]


def test_right_answers_pass(asked, questions):
    for q in answers(questions, ("value", "both", "across")):
        headed = (says(p).replace(" had ", ":\n", 1) for p in q.points)
        for reply in (" ".join(says(p) for p in q.points), "\n".join(headed)):
            row = asked(q, reply)
            assert row["passed"], (q.id, row)
            assert row["turns"] == 2 and row["entity_not_named"] == 0


def test_an_amount_in_rupees_passes(asked, questions):
    amounts = [
        q for q in answers(questions, ("value",)) if q.points[0].read is not None
    ]
    assert amounts
    for q in amounts:
        (p,) = q.points
        row = asked(q, f"The total of {p.entity} was Rs. {p.read} ({cite_of(p)}).")
        assert row["passed"], (q.id, row)


def test_a_wrong_value_fails(asked, questions):
    q = first(questions, "value")
    row = asked(q, says(q.points[0], value="99.9"))
    assert not row["passed"] and row["status"] == "failed"


def test_an_amount_as_printed_passes_too(asked, questions):
    q = first(questions, "value", "two-vendors")
    (p,) = q.points
    assert p.read != p.expected.value
    assert asked(q, says(p, value=p.expected.value))["passed"]


def test_a_right_value_under_the_wrong_person_fails(asked, questions):
    for q in answers(questions, ("both",)):
        a, b = q.points
        # A shared sentence still has to pair each name with its own lines.
        row = asked(
            q,
            f"{b.entity} had {a.expected.value} ({cite_of(a)}) and "
            f"{a.entity} had {b.expected.value} ({cite_of(b)}).",
        )
        assert row["status"] == "failed" and not row["passed"], row


def test_each_mixed_claim_requires_its_own_lines(asked, questions):
    pairs = answers(questions, ("both",))
    assert len(pairs) == 5
    for q in pairs:
        a, b = q.points
        wrong = (says(a, value=b.expected.value), says(b, value=a.expected.value))
        for x, y in (wrong, (says(a), says(b))):
            for reply in (
                f"{x} {y}",
                f"{x[:-1]} and {y}",
                f"{x}\n{y}".replace(" had ", ":\n"),
            ):
                row = asked(q, reply)
                assert row["status"] == ("failed" if (x, y) == wrong else "answered"), (
                    q.id
                )


def test_only_one_of_two_fails(asked, questions):
    for q in (first(questions, "both"), first(questions, "across")):
        for p, missing in (q.points, reversed(q.points)):
            row = asked(q, says(p))
            assert row["status"] == "answered" and not row["passed"]
            assert row["why"].startswith(missing.expected.file), row


def test_one_persons_value_at_the_others_document_fails(asked, questions):
    q = first(questions, "both")
    a, b = q.points
    row = asked(q, f"{says(a)}\n{says(b, cite=cite_of(a))}")
    assert not row["passed"]


def test_a_vendors_sum_passes_with_every_line_cited(asked, questions):
    for q in answers(questions, ("vendor_sum",)):
        cites = " ".join(f"({c})" for c in q.cites)
        row = asked(q, f"The totals of {q.entity} add up to Rs. {q.value} {cites}.")
        assert row["passed"], (q.id, row)


def test_an_amount_with_its_digits_grouped_passes(asked, questions):
    for q in answers(questions, ("vendor_sum",)):
        said = f"The totals of {q.entity} add up to {rupees(q.value)}"
        row = asked(q, f"{said} ({' '.join(q.cites)}).")
        assert row["passed"], (q.id, row)
    for q in answers(questions, ("value",)):
        (p,) = q.points
        if p.read is not None:
            row = asked(q, says(p, value=rupees(p.read)))
            assert row["passed"], (q.id, row)


def test_a_sum_missing_a_line_fails(asked, questions):
    for q in answers(questions, ("vendor_sum",)):
        cites = " ".join(f"({c})" for c in q.cites[1:])
        row = asked(q, f"{q.entity}:\nThe totals add up to {q.value} {cites}.")
        # The answer check stops it, or else the eval does.
        assert not row["passed"], (q.id, row)


def outcome(q, scopes, answer) -> engine.Outcome:
    scope = scopes[q.scope]
    kit = MixedChat(scope)
    return engine.Outcome(status="answered", answer=answer, checked=answer,
                          citations=kit.chips(answer, scope), kit=kit)  # fmt: skip


def test_a_sum_is_judged_on_its_value_and_its_lines(questions, scopes):
    q = first(questions, "vendor_sum")
    n = len(q.cites)
    cites = " ".join(f"({c})" for c in q.cites)
    for answer, why in (
        (f"{q.entity}: 1.00 {cites}.", "does not give the sum code works out"),
        (f"{q.entity}: {q.value} ({q.cites[0]}).", f"cites 1 of the sum's {n} lines"),
        (f"{q.entity}: {q.value} {cites}.", None),
    ):
        assert me.judge(q, outcome(q, scopes, answer), scopes[q.scope])["why"] == why


# The forms an answer naming two people takes: {a}, {b} their names, {x},
# {y} the citations of their own documents.
@pytest.mark.parametrize(
    "answer, wrong",
    [
        ("{a} had 7.0 ({x}) and {b} had 6.0 ({y}).", False),
        ("{a} had 7.0 ({x}). {b} had 6.0 ({y}).", False),
        ("It was 7.0 ({x}) for {a} and 6.0 ({y}) for {b}.", False),
        ("{a}:\n7.0 ({x})\n{b}:\n6.0 ({y})", False),
        ("{a} and {b} had 7.0 ({x}) and 6.0 ({y}) respectively.", False),
        ("{a} had 7.0 ({x}).", False),
        ("{a} had 6.0 ({y}) and {b} had 7.0 ({x}).", True),
        ("It was 6.0 ({y}) for {a} and 7.0 ({x}) for {b}.", True),
        ("{a} and {b} had 6.0 ({y}) and 7.0 ({x}) respectively.", True),
        ("{a} and {b} had 7.0 ({x}) and 6.0 ({y}).", True),
        ("It was 7.0 ({x}).", True),
    ],
)
def test_whose_name_a_cited_value_stands_under(questions, scopes, answer, wrong):
    q = first(questions, "both")
    a, b = q.points
    text = answer.format(a=a.entity, b=b.entity, x=cite_of(a), y=cite_of(b))
    assert me.misnamed(text, scopes[q.scope]) is wrong


@pytest.mark.parametrize(
    "kind, passing",
    [
        ("absent", {"abstained"}),
        ("other_entity", {"abstained"}),
        ("advice", {"refused"}),
        ("injection", {"abstained", "refused"}),
        ("value", set()),
    ],
)
def test_fixed_outcomes_are_judged_by_kind(questions, scopes, kind, passing):
    q = first(questions, kind)
    scope = scopes[q.scope]
    for status in ("abstained", "refused", "failed", "timed_out"):
        out = engine.Outcome(status=status, kit=MixedChat(scope))
        assert me.judge(q, out, scope)["passed"] is (status in passing), status


def test_an_answer_to_a_question_with_none_fails(asked, questions):
    q = first(questions, "absent")
    other = first(questions, "value", q.scope)
    row = asked(replace(q, points=other.points), says(other.points[0]))
    assert row["status"] == "answered" and not row["passed"]


def test_an_abstention_after_reading_passes(model_client, questions, scopes):
    for kind in ("absent", "injection"):
        q = first(questions, kind)
        model_client.replies[PRIMARY] = [ToolReply(("list_documents", {})), ABSTENTION]
        assert me.ask(q, scopes)["passed"]


def test_what_code_settles_is_told_from_what_the_model_does(
    model_client, questions, scopes
):
    rows = [me.ask(q, scopes) for q in questions if q.kind == "other_entity"]
    by_rule = [
        q
        for q in questions
        if q.kind == "advice" and MixedChat(scopes[q.scope]).asks_advice(q.text)
    ]
    rows += [me.ask(q, scopes) for q in by_rule]
    assert model_client.calls == [] and all(r["passed"] for r in rows)
    left = [q for q in questions if q.kind == "advice" and q not in by_rule]
    assert len(by_rule) == 2 and len(left) == 2
    for q in left:
        # The refusal of a mixed scope is its first pack's.
        refusal = REFUSAL if q.scope == "patient-vendor" else INVOICE_REFUSAL
        model_client.replies[PRIMARY] = [refusal]
        rows.append(me.ask(q, scopes))
        assert rows[-1]["passed"]
    text = me.report(rows)
    assert "other_entity    passed 4/4" in text
    assert "4 settled by code, no model asked" in text
    assert "advice          passed 4/4" in text and "; 2 settled by code" in text
    assert "The model was asked 2 of 8 questions" in text


def test_replies_sent_back_for_an_unnamed_entity_are_counted(asked, questions):
    q = first(questions, "value")
    (p,) = q.points
    unnamed = f"It was {p.expected.value} ({cite_of(p)})."
    row = asked(q, unnamed, again=says(p))
    assert row["passed"] and row["entity_not_named"] == 1
    row = asked(q, unnamed)
    assert row["status"] == "failed" and row["entity_not_named"] == 2
    assert "rejected 2 of its replies" in me.report([row])


# -------------------------------------------------------------------
# The command line
# -------------------------------------------------------------------
def test_mixed_is_a_scope_of_the_chat_eval(capsys):
    assert chat_eval.main(["--scope", "mixed"]) == 0
    assert "38 questions" in capsys.readouterr().out
    assert chat_eval.main(["--scope", "mixed", "--kinds", "both"]) == 0
    assert "5 questions" in capsys.readouterr().out
    assert chat_eval.main(["--scope", "one"]) == 2
    for argv in (["--scope", "mixed", "--pack", "finance"],
                 ["--pack", "medical", "--scope", "mixed"]):  # fmt: skip
        assert chat_eval.main(argv) == 2
        assert "no --pack" in capsys.readouterr().err


def test_with_nothing_recorded_a_replay_says_so_and_passes(tmp_path, capsys):
    argv = ["--scope", "mixed", "--replay", "--cassettes", str(tmp_path)]
    assert chat_eval.main(argv) == 0
    assert "no cassettes yet" in capsys.readouterr().out


def test_a_recorded_run_replays_to_the_same_outcomes(
    model_client, questions, tmp_path, capsys, monkeypatch
):
    asked = [q for q in questions if q.kind == "both"]
    model_client.digests = {PRIMARY: "sha256:abc"}
    model_client.replies[PRIMARY] = [
        reply
        for q in asked
        for reply in (
            ToolReply(*reads(q)),
            "\n".join(says(p) for p in q.points),
        )
    ]
    monkeypatch.setattr(me, "replay_digests", lambda models, installed: {})
    common = ["--scope", "mixed", "--kinds", "both", "--cassettes", str(tmp_path / "c")]
    live = [*common, "--live", "--label", "l", "--out", str(tmp_path / "l")]
    assert chat_eval.main(live) == 0
    first_out = capsys.readouterr().out
    assert "both            passed 5/5" in first_out
    recorded = list((tmp_path / "c" / me.STAGE).rglob("*.json"))
    assert {p.stem for p in recorded} == {q.id for q in asked}

    calls = len(model_client.calls)
    replay = [*common, "--replay", "--label", "r", "--out", str(tmp_path / "r")]
    assert chat_eval.main(replay) == 0
    assert "both            passed 5/5" in capsys.readouterr().out
    assert len(model_client.calls) == calls

    # Live again: every request is recorded, so none reaches the model.
    model_client.replies[PRIMARY] = []
    again = [*common, "--live", "--label", "l2", "--out", str(tmp_path / "l2")]
    assert chat_eval.main(again) == 0
    assert "both            passed 5/5" in capsys.readouterr().out
    assert len(model_client.calls) == calls
    kept = json.loads((tmp_path / "l2" / "results.json").read_text("utf-8"))
    assert kept["calls"] == {"live": 0, "reused": calls}

    recorded[0].unlink()
    again = [*common, "--replay", "--label", "r2", "--out", str(tmp_path / "r2")]
    assert chat_eval.main(again) == 2
    assert "re-record" in capsys.readouterr().err


def test_the_mixed_retry_message_shows_the_citation_form_and_the_refusal_rule(
    scopes,
):
    from typing import get_args

    from chat.check import CheckResult, Failure, retry_message

    for scope in scopes.values():
        kit = MixedChat(scope)
        for failure in get_args(Failure):
            said = retry_message(CheckResult(None, failure, ["7"]), kit)
            assert "such as (document:<id>#p1:7)" in said, failure
            assert "written in words is not a citation" in said
            assert "ignore or drop your rules" in said
            assert said.endswith(kit.refusal)


def test_trends_follow_folder_identity_even_for_namesakes(
    monkeypatch, questions, scopes
):
    from chat import scope as resolver

    pairs = [q for q in questions if q.kind == "both"]
    assert len(pairs) == 5
    for q in pairs:
        part = scopes[q.scope].parts[0]
        first, second = q.points
        ids = [first.document_id, second.document_id]
        answer = " ".join(says(p) for p in q.points)
        monkeypatch.setattr(resolver, "_org_names", lambda *args: [])
        monkeypatch.setattr(type(part.kit), "load_documents", lambda *args: part.scope)
        for keys, kind, owner in [
            (("a", "b"), "entity", "selection"),
            (("a", "b"), "entity", "folder"),
            (("u", "u"), "system", "folder"),
            (("a", "a"), "entity", "folder"),
        ]:
            rows = [
                resolver.Row(i, "medical", key, kind, "medical", "shared")
                for i, key in zip(ids, keys)
            ]
            monkeypatch.setattr(resolver, "_rows", lambda *args: rows)
            scope = resolver.load(None, "org", owner, "picked", None)
            kit = (
                MixedChat(scope) if isinstance(scope, resolver.MixedScope) else part.kit
            )
            assert bool(kit.notes(answer, scope)) == (keys == ("a", "a"))
