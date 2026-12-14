"""
The invoice pack's chat (domains/finance/chat.py) on the chat core: one
folder in reach, its tools, sums worked out by code and cited to every
line used, the answer check holding an answer to them, the pack's refusal,
and a question about a folder answered end to end through the store.
See docs/adr/0018-domain-packs.md.
"""

import json
from decimal import Decimal

import psycopg
import pytest

import domains
import llm
from chat import engine, store
from chat.check import ABSTENTION, check
from conftest import ToolReply
from domains.finance import chat as invoice_chat
from domains.finance.chat import REFUSAL, InvoiceScope, scope_of
from test_invoice_pack import key
from tools.answers import Session

PRIMARY = llm.PRIMARY_MODEL
A = "00000000-0000-4000-8000-00000000000a"
B = "00000000-0000-4000-8000-00000000000b"
C = "00000000-0000-4000-8000-00000000000c"


def record(source: str, document_id: str) -> dict:
    data = key(source).model_dump(mode="json")
    data["document"]["document_id"] = document_id
    return data


def folder(open_document_id=None) -> InvoiceScope:
    rows = [
        (A, "a.pdf", "checks_passed", record("i01", A), "1" * 64),
        (B, "b.pdf", "needs_review", record("i02", B), "2" * 64),
        (C, "c.pdf", "processing", None, "3" * 64),  # not finished: left out
        ("00000000-0000-4000-8000-00000000000d", "a-again.pdf", "checks_passed",
         record("i01", A), "1" * 64),  # a copy: not read twice
    ]  # fmt: skip
    return scope_of(rows, "case-1", open_document_id)


def test_the_scope_is_the_folders_finished_invoices_once_each():
    scope = folder()
    assert [d.document_id for d in scope.documents] == [A, B]
    assert scope.left_out == 1
    assert scope.domain == "finance"
    assert not invoice_chat.CHAT.names_another("Kabir Sethi's invoice", scope)
    assert scope.documents[0].describe().startswith("tax invoice, ")


def test_the_chat_core_picks_the_scopes_pack():
    from chat.kit import kit_of

    assert kit_of(folder()) is domains.get("finance").chat
    assert engine.system_prompt(kit_of(folder())).startswith(
        "You answer questions about one folder of invoices"
    )
    # A patient's scope names the medical pack.
    from domains.medical.chat.scope import Scope

    assert kit_of(Scope("p", (), 0)) is domains.get("medical").chat


def test_listing_gives_each_invoices_total_with_its_line():
    done = invoice_chat.call(folder(), "list_invoices", {})
    assert done.ok and done.documents_read == [A, B]
    first = done.structured["result"]["documents"][0]
    assert first["vendor"] == key("i01").vendor.printed.name.text
    assert first["total"]["amount"] == f"{key('i01').totals.derived.total:.2f}"
    assert first["total"]["cite"].startswith(f"document:{A}#p")
    assert first["total"]["cite"] in done.structured["citations"]


def test_a_sum_is_worked_out_by_code_and_cited_to_every_line_used():
    done = invoice_chat.call(folder(), "find_invoice_values", {"amount": "total"})
    result = done.structured["result"]
    totals = [key(s).totals.derived.total for s in ("i01", "i02")]
    assert [v["amount"] for v in result["values"]] == [f"{t:.2f}" for t in totals]
    assert result["sum"]["sum"] == f"{sum(totals, Decimal(0)):.2f}"
    assert result["sum"]["count"] == 2
    assert result["sum"]["cite"].split() == [v["cite"] for v in result["values"]]

    # An answer giving the sum, cited to the lines it was worked out from,
    # passes the check; a sum the tool didn't give doesn't.
    session = Session()
    session.add(done.structured, done.for_model)
    cites = " ".join(f"({v['cite']})" for v in result["values"])
    good = f"The two invoices total {result['sum']['sum']} {cites}."
    assert (
        check("What do they total?", good, session, refusal=REFUSAL).kind == "answered"
    )
    wrong = f"The two invoices total {sum(totals) + 1:.2f} {cites}."
    assert (
        check("What do they total?", wrong, session, refusal=REFUSAL).failure
        == "unknown_number"
    )


def test_values_are_filtered_by_vendor_and_date():
    scope = folder()
    vendor = key("i02").vendor.printed.name.text
    done = invoice_chat.call(
        scope, "find_invoice_values", {"amount": "total", "vendor": vendor[:5]}
    )
    assert [v["document_id"] for v in done.structured["result"]["values"]] == [B]
    day = key("i01").details.derived.invoice_date.isoformat()
    done = invoice_chat.call(
        scope,
        "find_invoice_values",
        {"amount": "total", "date_from": day, "date_to": day},
    )
    assert [v["document_id"] for v in done.structured["result"]["values"]] == [A]
    nothing = invoice_chat.call(
        scope, "find_invoice_values", {"amount": "total", "vendor": "no such vendor"}
    )
    assert nothing.structured["result"]["values"] == []
    assert "sum" not in nothing.structured["result"]


def test_spend_over_time_groups_by_month_with_each_sum_cited_to_its_lines():
    scope = folder()
    done = invoice_chat.call(scope, "spend_over_time", {"group_by": "month"})
    assert done.ok
    result = done.structured["result"]
    listed = invoice_chat.call(scope, "find_invoice_values", {"amount": "total"})
    values = listed.structured["result"]["values"]
    months: dict[str, list[dict]] = {}
    for v in values:
        months.setdefault(v["date"][:7], []).append(v)
    assert [g["month"] for g in result["groups"]] == sorted(months)
    for g in result["groups"]:
        rows = months[g["month"]]
        total = sum((Decimal(v["amount"]) for v in rows), Decimal(0))
        assert g["sum"] == f"{total:.2f}"
        assert g["count"] == len(rows)
        assert g["cite"].split() == [v["cite"] for v in rows]
        assert all(c in done.structured["citations"] for c in g["cite"].split())
    assert result["undated"] == 0


def test_spend_over_time_groups_by_vendor_largest_first_and_filters():
    scope = folder()
    done = invoice_chat.call(scope, "spend_over_time", {"group_by": "vendor"})
    groups = done.structured["result"]["groups"]
    assert len(groups) == 2
    assert [Decimal(g["sum"]) for g in groups] == sorted(
        (Decimal(g["sum"]) for g in groups), reverse=True
    )
    vendor = key("i02").vendor.printed.name.text
    assert vendor in [g["vendor"] for g in groups]
    one = invoice_chat.call(
        scope, "spend_over_time", {"group_by": "vendor", "vendor": vendor[:5]}
    )
    assert [g["vendor"] for g in one.structured["result"]["groups"]] == [vendor]
    bad = invoice_chat.call(scope, "spend_over_time", {"group_by": "week"})
    assert not bad.ok


def test_a_group_sum_cited_to_another_groups_lines_fails_the_check():
    done = invoice_chat.call(folder(), "spend_over_time", {"group_by": "vendor"})
    first, second = done.structured["result"]["groups"]
    session = Session()
    session.add(done.structured, done.for_model)
    right = f"{first['vendor']} came to {first['sum']} ({first['cite']})."
    assert check("By vendor?", right, session, refusal=REFUSAL).kind == "answered"
    wrong = f"{first['vendor']} came to {first['sum']} ({second['cite']})."
    assert check("By vendor?", wrong, session, refusal=REFUSAL).kind != "answered"


def test_a_document_tool_reads_one_invoice_and_cites_it():
    done = invoice_chat.call(folder(A), "list_items", {"kind": "line_item"})
    assert done.ok and done.documents_read == [A]
    assert all(c.startswith(f"document:{A}#") for c in done.structured["citations"])
    missing = invoice_chat.call(folder(), "list_items", {"kind": "line_item"})
    assert not missing.ok and "list_invoices" in missing.for_model


def test_bad_calls_are_errors_for_the_model():
    assert not invoice_chat.call(folder(), "list_documents", {}).ok  # medical tool
    bad = invoice_chat.call(folder(), "find_invoice_values", {"amount": "tip"})
    assert not bad.ok and json.loads(bad.for_model)["error"] == "malformed_arguments"


def test_advice_is_refused_by_code_in_the_packs_words():
    def chat(*a, **kw):
        raise AssertionError("no model is asked")

    for q in ("Should I pay this invoice?", "Can I claim ITC on this?"):
        out = engine.answer(folder(), q, chat=chat)
        assert out.status == "refused" and out.shown == REFUSAL
    assert not invoice_chat.asks_advice("Was IGST charged on the Sharma invoice?")
    # The model's own refusal, in the pack's words, passes the check.
    assert check("q", REFUSAL, Session(), refusal=REFUSAL).kind == "refused"


def test_an_answer_is_checked_and_chipped(model_client):
    scope = folder()
    done = invoice_chat.call(scope, "find_invoice_values", {"amount": "total"})
    first = done.structured["result"]["values"][0]
    answer = f"The first invoice's total is {first['amount']} ({first['cite']})."
    model_client.replies[PRIMARY] = [
        ToolReply(("find_invoice_values", {"amount": "total"})),
        answer,
    ]
    out = engine.answer(scope, "What is the first invoice's total?")
    assert out.status == "answered" and out.answer == answer
    assert out.tool_calls == {"find_invoice_values": 1}
    (chip,) = out.citations
    assert chip["document_id"] == A and chip["review"] == "unread"
    # The pack's prompt was the one sent.
    assert model_client.calls[0]["messages"][0]["content"].startswith(
        "You answer questions about one folder of invoices"
    )


# -------------------------------------------------------------------
# Through the store, against the database
# -------------------------------------------------------------------
@pytest.fixture
def connect(database_url):
    return lambda: psycopg.connect(database_url)


@pytest.mark.db
def test_a_question_about_a_folder_is_answered_through_the_store(
    db, connect, model_client
):
    from db_rows import add_case, add_case_document

    case = add_case(db)
    docs = []
    with db.cursor() as cur:
        for source in ("i01", "i02"):
            doc = add_case_document(db, case, f"/x/{source}")
            cur.execute(
                "INSERT INTO insights (document_id, status) VALUES (%s, 'checks_passed')",
                (doc,),
            )
            data = record(source, doc)
            cur.execute(
                "INSERT INTO document_records (document_id, schema_version, record)"
                " VALUES (%s, %s, %s)",
                (doc, data["schema_version"], json.dumps(data)),
            )
            docs.append(doc)
        cur.execute(
            "INSERT INTO chat_conversations (folder_id, org_id)"
            " SELECT id, org_id FROM folders WHERE id = %s RETURNING id, org_id::text",
            (case,),
        )
        conversation, org = cur.fetchone()
        cur.execute(
            "INSERT INTO chat_turns (conversation_id, seq, question)"
            " VALUES (%s, 1, 'What do the invoices total?') RETURNING id::text",
            (conversation,),
        )
        (turn,) = cur.fetchone()

    from chat import scope as chat_scope

    scope = chat_scope.load(db, org, "folder", case, None)
    done = invoice_chat.call(scope, "find_invoice_values", {"amount": "total"})
    result = done.structured["result"]
    cites = " ".join(f"({v['cite']})" for v in result["values"])
    answer = f"They total {result['sum']['sum']} {cites}."
    model_client.replies[PRIMARY] = [
        ToolReply(("find_invoice_values", {"amount": "total"})),
        answer,
    ]
    out = store.run_turn(turn, connect)
    assert out.status == "answered"
    with db.cursor() as cur:
        cur.execute(
            "SELECT status, answer, documents_read, jsonb_array_length(citations)"
            " FROM chat_turns WHERE id = %s",
            (turn,),
        )
        status, stored, read, chips = cur.fetchone()
        cur.execute(
            "SELECT bool_and(prompt_hash = %s) FROM chat_model_calls WHERE turn_id = %s",
            (engine.prompt_hash(domains.get("finance").chat), turn),
        )
        (hashed,) = cur.fetchone()
    assert (status, stored, chips) == ("answered", answer, 2)
    assert sorted(read) == sorted(docs) and hashed

    # Deleting the folder hides its conversation: a new question isn't claimed.
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO chat_turns (conversation_id, seq, question)"
            " VALUES (%s, 2, 'Again?') RETURNING id::text",
            (conversation,),
        )
        (again,) = cur.fetchone()
        cur.execute("UPDATE folders SET deleted_at = now() WHERE id = %s", (case,))
    assert store.run_turn(again, connect) is None
    assert ABSTENTION  # the core's sentence is the same for every pack


# -------------------------------------------------------------------
# The pack's chat fault check
# -------------------------------------------------------------------
def test_a_sum_cited_to_one_of_its_lines_fails_the_check():
    done = invoice_chat.call(folder(), "find_invoice_values", {"amount": "total"})
    result = done.structured["result"]
    session = Session()
    session.add(done.structured, done.for_model)
    first = result["values"][0]["cite"]
    one = f"They total {result['sum']['sum']} ({first})."
    assert (
        check("What do they total?", one, session, refusal=REFUSAL).failure
        == "unknown_number"
    )
    # The one invoice's own amount, cited to its line, still passes.
    own = f"The first is {result['values'][0]['amount']} ({first})."
    assert check("What is the first?", own, session, refusal=REFUSAL).kind == "answered"


def test_the_invoice_chat_fault_check_passes_at_its_baseline():
    from evals import chat_faultcheck, finance_chat_faultcheck as icf

    result = icf.run()
    baseline = json.loads(icf.BASELINE.read_text(encoding="utf-8"))
    assert result.clean > 0 and not result.clean_failed
    assert chat_faultcheck.gate(result, baseline, icf.FAULTS) == []
    # Every fault is caught on the synthetic folders: none is a blind spot.
    assert all(result.caught[f] == result.injected[f] > 0 for f in icf.FAULTS)
    # The medical pack's baseline is not this one.
    assert icf.BASELINE != chat_faultcheck.BASELINE
    assert chat_faultcheck.main(["--pack", "finance"]) == 0


def test_a_chip_names_the_part_a_review_names_and_its_review():
    from datetime import datetime, timezone

    from domains.finance import review
    from record.common import ItemStatus, Provenance
    from record.review import ReviewRequest

    data = record("i01", A)
    data["totals"]["provenance"] = Provenance(
        run_id="r", node="finish", status=ItemStatus.VALIDATED
    ).model_dump(mode="json")
    corrected = review.apply_review(
        domains.get("finance").load_record(data),
        ReviewRequest(
            action="correct",
            item_id="totals",
            field="total",
            value="Rs. 10,470.00",
            reviewer="Asha Rao",
            at=datetime(2026, 12, 6, tzinfo=timezone.utc),
        ),  # fmt: skip
    ).record.model_dump(mode="json")
    scope = scope_of([(A, "a.pdf", "needs_review", corrected, None)], "case-1", None)
    done = invoice_chat.call(scope, "find_invoice_values", {"amount": "total"})
    (value,) = done.structured["result"]["values"]
    assert value["amount"] == "10470.00"  # the reviewed view is what is read
    (chip,) = invoice_chat.chips(f"It is {value['amount']} ({value['cite']}).", scope)
    # The store marks a chip "corrected since" by this id (backend chat.go).
    assert chip["item_id"] == "totals" and chip["review"] == "corrected"
    vendor = key("i01").vendor.printed.name.citation
    cite = f"document:{A}#p{vendor.page}:{vendor.first_line}"
    (chip,) = invoice_chat.chips(f"From ({cite}).", scope)
    assert chip["item_id"] == "vendor" and chip["review"] == "unread"


def test_the_values_tool_says_which_amounts_an_invoice_holds():
    # A live answer to "How much TDS was deducted?" gave the GST heads
    # instead: nothing told the model TDS is no amount the tools read.
    from typing import get_args

    spec = next(
        s["function"] for s in invoice_chat.specs()
        if s["function"]["name"] == invoice_chat.FIND_INVOICE_VALUES
    )  # fmt: skip
    text = spec["description"]
    amounts = get_args(
        invoice_chat.FindInvoiceValuesInput.model_fields["amount"].annotation
    )
    for amount in amounts:
        assert amount.lower() in text.lower(), amount
    assert "TDS" in text and "abstention" in text


def test_the_list_tool_sends_a_count_to_the_tools_that_work_it_out():
    # Live counts were made by counting list_invoices' entries, uncited.
    text = {s["function"]["name"]: s["function"]["description"]
            for s in invoice_chat.specs()}  # fmt: skip
    listing = text[invoice_chat.LIST_INVOICES]
    assert "Never count this list yourself" in listing
    for tool in (invoice_chat.FIND_INVOICE_VALUES, invoice_chat.SPEND_OVER_TIME):
        assert tool in listing and "count" in text[tool]
    from domains.finance import mcp as invoice_mcp

    served = {t.name: t.description for t in invoice_mcp.FOLDER_TOOLS}
    assert invoice_chat.COUNT_BY_CODE in served[invoice_chat.LIST_INVOICES]


def test_each_value_names_its_invoices_file():
    # A live question by file name ("the total of i13_tax_invoice.pdf") was
    # abstained on: the value tool named each invoice by id, vendor and date.
    done = invoice_chat.call(folder(), "find_invoice_values", {"amount": "total"})
    values = done.structured["result"]["values"]
    assert [v["original_name"] for v in values] == ["a.pdf", "b.pdf"]
    spec = next(
        s["function"] for s in invoice_chat.specs()
        if s["function"]["name"] == invoice_chat.FIND_INVOICE_VALUES
    )  # fmt: skip
    assert "file name" in spec["description"]


def test_a_file_name_the_value_tool_returned_is_no_number_of_the_answer():
    rows = [(A, "i13_tax_invoice.pdf", "checks_passed", record("i01", A), None)]
    scope = scope_of(rows, "case-1", None)
    done = invoice_chat.call(scope, "find_invoice_values", {"amount": "total"})
    (value,) = done.structured["result"]["values"]
    session = Session()
    session.add(done.structured, done.for_model)
    answer = f"The total of i13_tax_invoice.pdf is {value['amount']} ({value['cite']})."
    assert check("q", answer, session, refusal=REFUSAL).kind == "answered"
    # A name no tool returned keeps its digits.
    other = answer.replace("i13_tax_invoice.pdf", "i14_tax_invoice.pdf")
    assert check("q", other, session, refusal=REFUSAL).failure == "unknown_number"


@pytest.mark.parametrize("group_by", ["month", "vendor"])
def test_spend_over_time_gives_the_total_of_its_groups(group_by):
    # A live answer added six month sums itself and got the whole wrong.
    done = invoice_chat.call(folder(), "spend_over_time", {"group_by": group_by})
    result = done.structured["result"]
    groups = result["groups"]
    total = result["total"]
    assert total["sum"] == f"{sum(Decimal(g['sum']) for g in groups):.2f}"
    assert total["count"] == sum(g["count"] for g in groups)
    lines = [c for g in groups for c in g["cite"].split()]
    assert sorted(total["cite"].split()) == sorted(lines)
    assert all(c in done.structured["citations"] for c in total["cite"].split())
    # The total, cited to every line it adds, passes the check.
    session = Session()
    session.add(done.structured, done.for_model)
    cites = " ".join(f"({c})" for c in total["cite"].split())
    good = f"They total {total['sum']} {cites}."
    assert check("q", good, session, refusal=REFUSAL).kind == "answered"
    one = f"They total {total['sum']} ({lines[0]})."
    assert check("q", one, session, refusal=REFUSAL).failure == "unknown_number"


def test_spend_over_time_totals_an_undated_invoice_left_out_of_the_months():
    undated = record("i02", B)
    undated["details"]["derived"]["invoice_date"] = None
    rows = [
        (A, "a.pdf", "checks_passed", record("i01", A), None),
        (B, "b.pdf", "checks_passed", undated, None),
    ]
    done = invoice_chat.call(
        scope_of(rows, "case-1", None), "spend_over_time", {"group_by": "month"}
    )
    result = done.structured["result"]
    assert result["undated"] == 1
    assert [g["count"] for g in result["groups"]] == [1]
    totals = [key(s).totals.derived.total for s in ("i01", "i02")]
    assert result["total"]["sum"] == f"{sum(totals, Decimal(0)):.2f}"
    assert result["total"]["count"] == 2
    (cite_b,) = [c for c in result["total"]["cite"].split() if B in c]
    assert cite_b in done.structured["citations"]


def test_spend_over_time_gives_no_total_when_it_read_nothing():
    done = invoice_chat.call(
        folder(), "spend_over_time", {"group_by": "vendor", "vendor": "no such"}
    )
    assert done.structured["result"]["groups"] == []
    assert "total" not in done.structured["result"]
    nothing = invoice_chat.call(
        folder(), "find_invoice_values", {"amount": "total", "vendor": "no such"}
    )
    assert "sum" not in nothing.structured["result"]


@pytest.mark.parametrize(
    "tool, key_name", [("find_invoice_values", "sum"), ("spend_over_time", "total")]
)
def test_currency_specific_sums(tool, key_name):
    scope = folder()
    p = scope.documents[0].record.details.printed
    p.currency = p.invoice_number.model_copy(update={"text": "usd"})
    args = (
        {"amount": "total"}
        if tool == "find_invoice_values"
        else {"amount": "total", "group_by": "month"}
    )
    done = invoice_chat.call(scope, tool, args)
    r = done.structured["result"]
    assert key_name not in r
    assert {g["currency"] for g in r[key_name + "s"]} == {"INR", "USD"}
    for g in r[key_name + "s"]:
        assert g["count"] == 1 and (A if g["currency"] == "USD" else B) in g["cite"]
    session = Session()
    session.add(done.structured, done.for_model)
    total = sum(Decimal(g["sum"]) for g in r[key_name + "s"])
    cites = " ".join(done.structured["citations"])
    assert not check("q", f"Total {total} {cites}", session, refusal=REFUSAL).ok
    foreign = invoice_chat.call(
        scope, tool, {**args, "vendor": scope.documents[0].vendor}
    )
    assert foreign.structured["result"][key_name]["currency"] == "USD"
