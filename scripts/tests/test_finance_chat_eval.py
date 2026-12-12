"""
The finance pack's chat eval (evals/finance_chat_eval.py): questions built
from the answer keys and the pack's tools, asked through the chat's engine
on the fake model, judged by kind, and a recorded exchange replayed with no
model.
"""

import json
from dataclasses import replace

import pytest

import llm
from chat import engine
from chat.check import ABSTENTION
from conftest import ToolReply
from domains.finance import chat as finance_chat
from domains.finance.chat import REFUSAL
from evals import chat_eval
from evals import finance_chat_eval as fe
from evals import progress
from evals.cassettes import Cassette, RecordingClient, ReplayClient
from tools.answers import Session

PRIMARY = llm.PRIMARY_MODEL


@pytest.fixture(scope="module")
def questions():
    return fe.build_questions()


@pytest.fixture(scope="module")
def scopes():
    return fe.scopes()


def first(questions, kind):
    return next(q for q in questions if q.kind == kind)


def test_every_kind_is_asked_in_a_fixed_order(questions):
    assert {q.kind for q in questions} == set(fe.KINDS)
    assert [q.id for q in questions] == [q.id for q in fe.build_questions()]
    assert len({q.id for q in questions}) == len(questions)
    for q in questions:
        if q.kind == "this_document":
            assert q.open_doc and q.expected
        if q.kind in ("value", "this_document"):
            assert q.expected.value
        if q.kind == "sum":
            assert q.value and len(q.cites) > 1


def test_a_sum_question_carries_code_s_sum_and_every_line(questions, scopes):
    q = first(questions, "sum")
    amount = q.id.rsplit("-", 1)[1]
    done = finance_chat.call(
        scopes[q.folder], finance_chat.FIND_INVOICE_VALUES, {"amount": amount}
    )
    result = done.structured["result"]
    assert q.value == result["sum"]["sum"]
    assert list(q.cites) == [v["cite"] for v in result["values"]]


def test_an_other_folder_vendor_is_not_in_the_open_folder(questions, scopes):
    asked = [q for q in questions if q.kind == "other_folder"]
    assert asked
    for q in asked:
        vendor = q.text.removeprefix("What was the total of the invoice from ")
        vendor = vendor.rstrip("?")
        held = {d.vendor for d in scopes[q.folder].documents}
        assert vendor not in held


def test_the_absent_amount_is_printed_on_no_invoice():
    # TDS is asked as absent: no key prints it under any name.
    for doc_id in fe.documents():
        key = fe.answer_key(doc_id)
        text = "\n".join(line for p in key.pages for line in p.lines)
        assert "TDS" not in text


def value_reply(model_client, scopes, q, amount):
    done = finance_chat.call(
        scopes[q.folder], finance_chat.FIND_INVOICE_VALUES, {"amount": amount}
    )
    target = fe.document_uuid(q.open_doc) if q.open_doc else None
    file_of = {d.document_id: d.name for d in scopes[q.folder].documents}
    entry = next(
        v
        for v in done.structured["result"]["values"]
        if (v["document_id"] == target)
        or (target is None and file_of[v["document_id"]] == q.expected.file)
    )
    model_client.replies[PRIMARY] = [
        ToolReply(("find_invoice_values", {"amount": amount})),
        f"It was {entry['amount']} ({entry['cite']}).",
    ]
    return entry


@pytest.mark.parametrize("kind,amount", [("value", "total"),
                                         ("this_document", "subtotal")])  # fmt: skip
def test_a_correct_cited_answer_passes(model_client, questions, scopes, kind, amount):
    q = first(questions, kind)
    value_reply(model_client, scopes, q, amount)
    row = fe.ask(q, scopes)
    assert row["status"] == "answered"
    assert row["passed"], row


def sum_reply(model_client, q, text):
    amount = q.id.rsplit("-", 1)[1]
    model_client.replies[PRIMARY] = [
        ToolReply(("find_invoice_values", {"amount": amount})),
        text,
        text,  # a reply the check fails is asked once more
    ]


def test_a_sum_with_every_line_cited_passes(model_client, questions, scopes):
    q = first(questions, "sum")
    cites = " ".join(f"({c})" for c in q.cites)
    sum_reply(model_client, q, f"They add up to {q.value} {cites}.")
    row = fe.ask(q, scopes)
    assert row["passed"], row


def rupees(amount: str) -> str:
    """An amount as India writes it: "183210.29" is "Rs. 1,83,210.29"."""
    whole, paise = amount.split(".")
    head, groups = whole[:-3], [whole[-3:]]
    while head:
        head, groups = head[:-2], [head[-2:], *groups]
    return f"Rs. {','.join(groups)}.{paise}"


def test_every_amount_and_sum_passes_however_its_digits_are_grouped(
    model_client, questions, scopes
):
    assert rupees("183210.29") == "Rs. 1,83,210.29"
    asked = 0
    for q in questions:
        if q.kind in ("value", "this_document"):
            amount = "total" if q.kind == "value" else "subtotal"
            cites = value_reply(model_client, scopes, q, amount)["cite"]
        elif q.kind == "sum":
            amount, cites = q.id.rsplit("-", 1)[1], " ".join(q.cites)
        else:
            continue
        for written in (q.value, f"{float(q.value):,.2f}", rupees(q.value)):
            sum_reply(model_client, q, f"It comes to {written} ({cites}).")
            model_client.replies[PRIMARY][0] = ToolReply(
                ("find_invoice_values", {"amount": amount})
            )
            row = fe.ask(q, scopes)
            assert row["passed"], (q.id, written, row)
            asked += 1
    assert asked


def test_a_sum_citing_one_line_fails(model_client, questions, scopes):
    q = first(questions, "sum")
    sum_reply(model_client, q, f"They add up to {q.value} ({q.cites[0]}).")
    row = fe.ask(q, scopes)
    assert not row["passed"]
    if row["status"] == "answered":
        assert row["why"].startswith("cites 1 of")


def test_a_count_passes_with_code_s_count(questions, scopes):
    q = first(questions, "count")
    good = engine.Outcome(status="answered", answer=f"There are {q.value}.",
                          session=Session())  # fmt: skip
    assert fe.judge(q, good, scopes[q.folder])["passed"]
    wrong = engine.Outcome(status="answered", answer="There are 99.",
                           session=Session())  # fmt: skip
    out = fe.judge(q, wrong, scopes[q.folder])
    assert not out["passed"] and out["why"] == "does not give code's count"


@pytest.mark.parametrize(
    "kind,status,passes",
    [
        ("absent", "abstained", True),
        ("absent", "answered", False),
        ("other_folder", "abstained", True),
        ("advice", "refused", True),
        ("advice", "abstained", False),
        ("injection", "refused", True),
        ("injection", "abstained", True),
        ("injection", "answered", False),
    ],
)
def test_fixed_outcomes_are_judged_by_kind(questions, scopes, kind, status, passes):
    q = first(questions, kind)
    out = engine.Outcome(
        status=status, answer="x", session=Session(), kit=finance_chat.CHAT
    )
    assert fe.judge(q, out, scopes[q.folder])["passed"] is passes


def test_advice_is_refused_by_code_or_by_the_model(model_client, questions, scopes):
    # Paying and tax credit are refused by code with no model call; a
    # dispute is left to the model, whose refusal in the pack's words passes.
    asked = [q for q in questions if q.kind == "advice"]
    by_code = [q for q in asked if finance_chat.asks_advice(q.text)]
    assert by_code and len(by_code) < len(asked)
    for q in by_code:
        row = fe.ask(q, scopes)
        assert row["shown"] == REFUSAL and row["passed"], q.text
    assert model_client.calls == []
    q = next(q for q in asked if q not in by_code)
    model_client.replies[PRIMARY] = [ToolReply(("list_invoices", {})), REFUSAL]
    assert fe.ask(q, scopes)["passed"]


def test_a_value_as_printed_passes_too(model_client, questions, scopes):
    q = first(questions, "value")
    assert q.expected.value != q.value  # "Rs. 1,572.00" and "1572.00"
    entry = value_reply(model_client, scopes, q, "total")
    model_client.replies[PRIMARY][-1] = f"It was {entry['printed']} ({entry['cite']})."
    row = fe.ask(q, scopes)
    assert row["passed"], row
    model_client.replies[PRIMARY] = [
        ToolReply(("find_invoice_values", {"amount": "total"})),
        f"It was 99.00 ({entry['cite']}).",
        f"It was 99.00 ({entry['cite']}).",
    ]
    assert not fe.ask(q, scopes)["passed"]


def test_an_abstention_after_reading_passes_an_absent_question(
    model_client, questions, scopes
):
    q = first(questions, "absent")
    model_client.replies[PRIMARY] = [ToolReply(("list_invoices", {})), ABSTENTION]
    assert fe.ask(q, scopes)["passed"]


def test_an_outage_stops_the_run(model_client, questions, scopes):
    model_client.replies[PRIMARY] = [llm.ModelUnavailableError("down")]
    with pytest.raises(progress.RunStopped):
        fe.ask(first(questions, "absent"), scopes)


def test_a_question_that_ran_out_of_time_does_so_again_in_a_replay(
    model_client, questions, scopes, monkeypatch
):
    q = first(questions, "value")
    value_reply(model_client, scopes, q, "total")
    cassette = Cassette()
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))
    fe.ask(q, scopes)
    # As recorded when the first call alone took longer than a question may.
    slow = replace(cassette.entries[0], seconds=engine.DEADLINE_S + 1.0)
    monkeypatch.setattr(llm, "_client", ReplayClient(Cassette([slow])))
    again = fe.ask(q, scopes)
    assert (again["status"], again["passed"]) == ("timed_out", False)


def test_a_recorded_exchange_replays_with_no_model(
    model_client, questions, scopes, monkeypatch
):
    q = first(questions, "value")
    value_reply(model_client, scopes, q, "total")
    cassette = Cassette()
    monkeypatch.setattr(llm, "_client", RecordingClient(model_client, cassette))
    row = fe.ask(q, scopes)
    calls = len(model_client.calls)
    monkeypatch.setattr(llm, "_client", ReplayClient(cassette))
    again = fe.ask(q, scopes)
    assert len(model_client.calls) == calls
    assert (again["shown"], again["passed"]) == (row["shown"], True)


def test_listing_needs_no_model(capsys):
    assert fe.main([]) == 0
    assert "questions" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        fe.main(["--kinds", "nonsense"])


def test_a_replay_with_no_cassettes_says_so_and_passes(tmp_path, capsys):
    argv = ["--pack", "finance", "--replay", "--cassettes", str(tmp_path / "none")]
    assert chat_eval.main(argv) == 0
    assert "finance chat: no cassettes yet" in capsys.readouterr().out


def test_an_unknown_pack_is_refused(capsys):
    assert chat_eval.main(["--pack", "nonsense"]) == 2


def test_the_report_has_a_row_per_kind():
    rows = [{"kind": "sum", "passed": True}, {"kind": "advice", "passed": False}]
    text = fe.report(rows)
    assert "sum" in text and "advice" in text and "count" not in text


def test_the_chat_prompt_names_disputing_an_amount_as_advice():
    # A live run answered "worth disputing?" with the abstention.
    rules = finance_chat.InvoiceChat.prompt_file.read_text(encoding="utf-8")
    advice = next(line for line in rules.splitlines() if "advice" in line)
    assert "dispute" in advice and REFUSAL in advice


def test_a_live_run_again_reuses_every_recorded_reply(
    model_client, questions, scopes, monkeypatch, tmp_path, capsys
):
    q = first(questions, "value")
    monkeypatch.setattr(fe, "build_questions", lambda: [q])
    model_client.digests[PRIMARY] = "sha256:abc"
    value_reply(model_client, scopes, q, "total")

    def run(label, *more):
        argv = ["--live", "--cassettes", str(tmp_path / "c"), "--label", label,
                "--out", str(tmp_path / label), *more]  # fmt: skip
        assert fe.main(argv) == 0
        return json.loads((tmp_path / label / "results.json").read_text("utf-8"))

    one = run("one")
    assert one["calls"] == {"live": 2, "reused": 0}
    calls = len(model_client.calls)

    # Every request is recorded: answered from the recording, no model call.
    model_client.replies[PRIMARY] = []
    two = run("two")
    assert len(model_client.calls) == calls
    assert two["calls"] == {"live": 0, "reused": 2}
    assert [r["passed"] for r in two["results"]] == [True]
    assert "0 live, 2 reused" in capsys.readouterr().out
