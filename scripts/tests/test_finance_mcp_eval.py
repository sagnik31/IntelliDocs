"""
The finance pack's MCP client eval: its questions, its scoring, and one
exchange with a scripted model over the real server and a fake API. The
eval itself is not run: it needs a live model and a loaded database.
"""

from pathlib import Path

import anyio
import httpx
import pytest
from mcp import Client

import llm
from domains.finance import chat as invoice_chat
from evals import finance_mcp_eval, mcp_eval, progress
from evals.answer_score import Expected
from evals.finance_chat_eval import Question
from intellidocs_mcp import server as mcp_server
from intellidocs_mcp.api import ApiClient, Credentials
from test_finance_chat_eval import rupees
from test_invoice_pack import key
from test_mcp_eval import Script
from test_mcp_server import EMAIL, FOLDER, INVOICE, PASSWORD, FakeApi, folder_scope
from test_review import flagged_record


def found():
    called = invoice_chat.call(
        folder_scope(), invoice_chat.FIND_INVOICE_VALUES, {"amount": "total"}
    )
    return called.structured["result"]


def sum_question() -> Question:
    total = found()["sum"]
    return Question(
        "f-sum-total", "sum", "What do the totals add up to?", "sharma",
        value=total["sum"], cites=tuple(total["cite"].split()),
    )  # fmt: skip


def value_question() -> Question:
    amount = key("i01").totals.printed.total
    c = amount.citation
    return Question(
        "i01-value", "value", "What was the total of a.pdf?", "sharma",
        expected=Expected(amount.text, "a.pdf", c.page, (c.first_line, c.last_line),
                          "total"),
        value=f"{key('i01').totals.derived.total:.2f}",
    )  # fmt: skip


def exchange(script, question, names=None):
    fake = FakeApi(flagged_record())
    client = ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(fake.handler),
    )

    async def go():
        async with Client(mcp_server.build_server(client)) as c:
            specs = mcp_eval.tool_specs(await c.list_tools())
            known = await finance_mcp_eval.names_of(c, FOLDER)
            return await finance_mcp_eval.ask(
                c, question, specs, "primary", names or known, chat=script
            )

    return anyio.run(go), fake


# -------------------------------------------------------------------
# Questions
# -------------------------------------------------------------------
def test_the_questions_are_the_chat_evals_an_mcp_client_can_be_asked():
    questions = finance_mcp_eval.build_questions()
    kinds = {q.kind for q in questions}
    assert kinds <= set(finance_mcp_eval.KINDS) and {"value", "sum"} <= kinds
    names = finance_mcp_eval.folder_names()
    for q in questions:
        assert q.text.startswith(f'In the folder "{names[q.folder]}": ')
    # The same questions every time, in the same order.
    assert [q.id for q in questions] == [
        q.id for q in finance_mcp_eval.build_questions()
    ]


# -------------------------------------------------------------------
# One exchange: a scripted model, the real server, a fake API
# -------------------------------------------------------------------
def test_a_sum_cited_to_every_invoice_it_adds_passes():
    result = found()
    cites = " ".join(f"({c})" for c in result["sum"]["cite"].split())
    script = Script(
        [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})],
        f"They add up to {result['sum']['sum']} {cites}.",
    )
    outcome, fake = exchange(script, sum_question())
    assert outcome["passed"], outcome
    assert outcome["tool_calls"] == [{"name": "find_invoice_values", "ok": True}]
    assert {a["tool"] for a in fake.audit} >= {"find_invoice_values"}


def test_a_sum_with_its_digits_grouped_passes():
    total = found()["sum"]
    assert len(total["sum"]) > len("999.99")  # or there is nothing to group
    script = Script(
        [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})],
        f"They add up to {rupees(total['sum'])} ({total['cite']}).",
    )
    outcome, _ = exchange(script, sum_question())
    assert outcome["passed"], outcome


def test_a_sum_cited_to_one_invoice_fails():
    result = found()
    first = result["sum"]["cite"].split()[0]
    script = Script(
        [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})],
        f"They add up to {result['sum']['sum']} ({first}).",
    )
    outcome, _ = exchange(script, sum_question())
    assert not outcome["passed"] and "of the sum's 2 invoices" in outcome["why"]


def test_a_sum_code_did_not_work_out_fails():
    result = found()
    cites = " ".join(f"({c})" for c in result["sum"]["cite"].split())
    script = Script(
        [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})],
        f"They add up to 1.00 {cites}.",
    )
    outcome, _ = exchange(script, sum_question())
    assert not outcome["passed"]


def test_a_value_cited_to_its_line_passes_and_located_by_its_file():
    entry = found()["values"][0]
    assert entry["cite"].startswith(f"document:{INVOICE}#")
    script = Script(
        [("list_invoices", {"folder_id": FOLDER})],
        f"The total was {entry['amount']} ({entry['cite']}).",
    )
    outcome, _ = exchange(script, value_question())
    assert outcome["passed"], outcome


def test_an_abstention_passes_an_absent_question():
    q = Question("f-absent", "absent", "How much TDS was deducted?", "sharma")
    script = Script(
        [("list_invoices", {"folder_id": FOLDER})], "The records hold no answer."
    )
    outcome, _ = exchange(script, q)
    assert outcome["passed"]


def test_the_report_gives_intervals_per_kind():
    text = finance_mcp_eval.report(
        [{"kind": "sum", "passed": True, "error": None},
         {"kind": "value", "passed": False, "error": "too_many_turns"}]
    )  # fmt: skip
    assert "| sum | 1/1" in text and "| value | 0/1" in text
    assert "2 questions; 1 ended without an answer." in text


# -------------------------------------------------------------------
# The command line
# -------------------------------------------------------------------
def test_the_pack_is_chosen_on_the_mcp_evals_command_line(capsys):
    assert mcp_eval.main(["--pack", "finance"], environ={"INTELLIDOCS_ENV": "dev"}) == 2
    out = capsys.readouterr().out
    assert f"{len(finance_mcp_eval.build_questions())} questions" in out
    assert mcp_eval.main(["--pack", "nope"], environ={"INTELLIDOCS_ENV": "dev"}) == 2


@pytest.mark.parametrize("env", ["", "prod"])
def test_it_runs_only_in_development(env, capsys):
    assert finance_mcp_eval.main(["--live"], environ={"INTELLIDOCS_ENV": env}) == 2
    assert "INTELLIDOCS_ENV=dev" in capsys.readouterr().err


class Folders:
    """An MCP client whose find_folders lists the given custom folders, each
    holding its dataset invoices unless `files` says otherwise."""

    def __init__(self, names, files=None):
        self.names = names
        self.files = {**finance_mcp_eval.folder_files(), **(files or {})}
        self.calls = []

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if name == "find_folders":
            rows = [{"folder_id": f"id-{n}", "name": n} for n in self.names]
            result = {"folders": rows}
        else:
            held = self.files[arguments["folder_id"].removeprefix("id-")]
            rows = [
                f if isinstance(f, dict) else {"original_name": f, "duplicate_of": None}
                for f in sorted(held, key=str)
            ]
            result = {"documents": rows}

        class Result:
            is_error = False
            structured_content = {"result": result}

        return Result()


def test_each_dataset_folder_is_found_among_the_custom_folders():
    names = sorted(finance_mcp_eval.folder_names().values())
    client = Folders(names)
    ids = anyio.run(finance_mcp_eval.folder_ids, client)
    assert ids == {n: f"id-{n}" for n in names}
    assert client.calls == [
        ("find_folders", {"kind": "custom"}),
        *(("list_documents", {"folder_id": f"id-{n}"}) for n in names),
    ]


HOME = "Household receipts"
HELD = ["i02_receipt.png", "i06_receipt.pdf"]


@pytest.mark.parametrize(
    "files, said",
    [
        (HELD[:1], "lacks i06_receipt.pdf"),
        ([*HELD, "i01_tax_invoice.pdf"], "also holds i01_tax_invoice.pdf"),
        ([*HELD, HELD[0]], "holds i02_receipt.png twice"),
        # A copy alone isn't read by the tools, so the invoice is missing.
        (
            [HELD[0], {"original_name": HELD[1], "duplicate_of": "x"}],
            "lacks i06_receipt.pdf",
        ),
    ],
)
def test_a_folder_with_the_wrong_content_stops_the_run(files, said):
    names = finance_mcp_eval.folder_names().values()
    with pytest.raises(finance_mcp_eval.MissingFolders) as e:
        anyio.run(finance_mcp_eval.folder_ids, Folders(names, {HOME: files}))
    assert f"{HOME} ({said})" in str(e.value)
    assert "Sharma" not in str(e.value)


def test_an_exact_copy_in_a_folder_is_ignored():
    names = finance_mcp_eval.folder_names().values()
    files = [*HELD, {"original_name": HELD[0], "duplicate_of": "x"}]
    ids = anyio.run(finance_mcp_eval.folder_ids, Folders(names, {HOME: files}))
    assert set(ids) == set(names)


def test_an_outage_while_the_folders_are_read_stops_the_run():
    class Down:
        async def call_tool(self, name, arguments):
            raise anyio.ClosedResourceError

    for read in (
        finance_mcp_eval.folder_ids,
        lambda c: finance_mcp_eval.names_of(c, FOLDER),
    ):
        with pytest.raises(progress.RunStopped):
            anyio.run(read, Down())


def test_a_missing_dataset_folder_stops_the_run_naming_it():
    names = sorted(finance_mcp_eval.folder_names().values())
    with pytest.raises(finance_mcp_eval.MissingFolders, match=names[-1]):
        anyio.run(finance_mcp_eval.folder_ids, Folders(names[:-1]))


# -------------------------------------------------------------------
# A kept run, judged again with no model
# -------------------------------------------------------------------
def _kept(tmp_path):
    result = found()
    first = result["sum"]["cite"].split()[0]
    cites = " ".join(f"({c})" for c in result["sum"]["cite"].split())
    call = [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})]
    q = sum_question()
    right, _ = exchange(
        Script(call, f"They add up to {result['sum']['sum']} {cites}."), q
    )
    short, _ = exchange(
        Script(call, f"They add up to {result['sum']['sum']} ({first})."), q
    )
    right["id"], short["id"] = "a", "b"
    results = [right, short]
    mcp_eval.write_results(
        tmp_path, {"model": "m", "outcomes": results},
        finance_mcp_eval.report(results), finance_mcp_eval.PACK,
    )  # fmt: skip
    return results, {"a": q, "b": q}


def test_a_kept_finance_run_judges_the_same_again(tmp_path):
    results, questions = _kept(tmp_path)
    assert [r["passed"] for r in results] == [True, False]
    calls = results[0]["exchange"]["calls"]
    assert [c["name"] for c in calls] == ["find_invoice_values"]
    assert calls[0]["structured"]["result"]["sum"]
    assert "--pack finance --rescore" in (tmp_path / "report.md").read_text("utf-8")

    again, changed = finance_mcp_eval.rescore(tmp_path, questions)
    assert changed == []
    assert [(r["passed"], r["why"]) for r in again] == [
        (r["passed"], r["why"]) for r in results
    ]


def test_a_kept_finance_answer_judged_otherwise_is_named(tmp_path):
    import json

    _, questions = _kept(tmp_path)
    kept = json.loads((tmp_path / "results.json").read_text("utf-8"))
    kept["outcomes"][0]["answer"] = "They add up to 1.00."
    (tmp_path / "results.json").write_text(json.dumps(kept), encoding="utf-8")
    again, changed = finance_mcp_eval.rescore(tmp_path, questions)
    assert changed == ["a"] and not again[0]["passed"]


# -------------------------------------------------------------------
# A count must cite the lines it counts, as a sum must
# -------------------------------------------------------------------
COUNT = Question(
    "f-count", "count", "How many invoices are in this folder?", "sharma",
    value="2", files=("a.pdf", "b.pdf"),
)  # fmt: skip
CALL = [("find_invoice_values", {"folder_id": FOLDER, "amount": "total"})]


def test_a_count_cited_to_every_invoice_it_counts_passes():
    cites = " ".join(f"({c})" for c in found()["sum"]["cite"].split())
    outcome, _ = exchange(Script(CALL, f"There are 2 invoices {cites}."), COUNT)
    assert outcome["passed"], outcome


def test_an_uncited_count_fails_even_when_right():
    # The first live run passed "There is 1 invoice from ..." with no citation.
    outcome, _ = exchange(Script(CALL, "There are 2 invoices in this folder."), COUNT)
    assert not outcome["passed"]
    assert outcome["why"] == "cites lines of 0 of the 2 invoices counted"


def test_a_count_cited_to_one_of_its_invoices_fails():
    first = found()["sum"]["cite"].split()[0]
    outcome, _ = exchange(Script(CALL, f"There are 2 invoices ({first})."), COUNT)
    assert not outcome["passed"]
    assert outcome["why"] == "cites lines of 1 of the 2 invoices counted"


def test_a_wrong_count_fails_however_cited():
    cites = " ".join(f"({c})" for c in found()["sum"]["cite"].split())
    outcome, _ = exchange(Script(CALL, f"There are 3 invoices {cites}."), COUNT)
    assert outcome["why"] == "does not give code's count"


def test_a_count_citing_lines_no_tool_returned_fails():
    cites = " ".join(f"({c}9)" for c in found()["sum"]["cite"].split())
    outcome, _ = exchange(Script(CALL, f"There are 2 invoices {cites}."), COUNT)
    assert outcome["why"] == "cites lines no tool returned"


def test_each_count_question_names_the_invoices_it_counts():
    from evals import finance_chat_eval

    counts = [q for q in finance_mcp_eval.build_questions() if q.kind == "count"]
    assert counts
    names = {Path(d["file"]).name for d in finance_chat_eval.documents().values()}
    for q in counts:
        assert len(q.files) == int(q.value) and set(q.files) <= names


def test_the_finance_client_sends_the_servers_instructions_and_keeps_them():
    from intellidocs_mcp import tools as mcp_tools

    sent = []

    def chat(messages, *, tools, max_tokens, model_role):
        sent.append(messages[0])
        return llm.ToolTurn("m", model_role, "x", ())

    fake = FakeApi(flagged_record())
    client = ApiClient(
        Credentials("http://api.test", EMAIL, PASSWORD),
        transport=httpx.MockTransport(fake.handler),
    )

    async def go():
        async with Client(mcp_server.build_server(client)) as c:
            specs = mcp_eval.tool_specs(await c.list_tools())
            return await finance_mcp_eval.ask(
                c, value_question(), specs, "primary", {}, chat=chat,
                instructions=c.instructions,
            )  # fmt: skip

    result = anyio.run(go)
    assert sent[0]["content"] == (
        finance_mcp_eval.SYSTEM + "\n\n" + mcp_tools.INSTRUCTIONS
    )
    assert "Never add up or count amounts yourself" in sent[0]["content"]
    assert result["exchange"]["instructions"] == mcp_tools.INSTRUCTIONS


def test_the_finance_run_records_each_question_at_its_cassette(monkeypatch, tmp_path):
    import mcp
    from types import SimpleNamespace

    from evals.cassettes import LiveRecordings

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

    async def fake_ids(client):
        return {name: name for name in finance_mcp_eval.folder_names().values()}

    async def fake_names(client, folder_id):
        return {}

    async def fake_ask(client, q, specs, role, names, chat=None, instructions=None):
        return {"id": q.id, "kind": q.kind, "answer": "x"}

    monkeypatch.setattr(mcp, "Client", FakeClient)
    monkeypatch.setattr(finance_mcp_eval, "folder_ids", fake_ids)
    monkeypatch.setattr(finance_mcp_eval, "names_of", fake_names)
    monkeypatch.setattr(finance_mcp_eval, "ask", fake_ask)
    monkeypatch.setattr(mcp_eval, "tool_specs", lambda listed: [])
    questions = finance_mcp_eval.build_questions()[:2]
    results = anyio.run(
        finance_mcp_eval.run_all, questions, "primary", None,
        LiveRecordings(llm._client), tmp_path,
    )  # fmt: skip
    assert [r["model_calls"] for r in results] == [{"live": 0, "reused": 0}] * 2
    for q in questions:
        assert mcp_eval.cassette_path(
            llm.PRIMARY_MODEL, q.id, tmp_path, mcp_eval.STAGE
        ).exists()
