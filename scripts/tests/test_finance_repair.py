"""
The finance pack's repair eval: its cases (evals/finance_repair_cases.py)
and its runner (evals/finance_repair.py), through the graph's repair and
validate nodes with the fake model client.
"""

import json

import pytest
from conftest import ToolReply

import llm
from domains.finance import parts
from domains.finance.validators import Severity
from evals import finance_repair, finance_repair_cases, finance_run, repair
from evals import repair_cases
from evals.finance_faultcheck import (
    answer_key,
    clean_case,
    documents,
    outcome,
    parse_of,
)

PRIMARY = llm.PRIMARY_MODEL


@pytest.fixture(autouse=True)
def own_history(tmp_path, monkeypatch):
    # A replay expects the model build of the pack's latest live run; each
    # test has its own, empty history.
    monkeypatch.setattr(finance_run, "HISTORY_DIR", tmp_path / "history")


@pytest.fixture(scope="module")
def built():
    return finance_repair_cases.build()


def one_page(built, fault: str):
    """A case of `fault` on a one-page invoice: one reply per repair."""
    return next(
        c for c in built if c.fault == fault and documents()[c.doc_id]["pages"] == 1
    )


# -------------------------------------------------------------------
# The cases
# -------------------------------------------------------------------
def test_the_committed_cases_are_in_step_with_the_dataset_and_faults(built):
    committed = finance_repair_cases.CASES_FILE.read_text(encoding="utf-8")
    assert committed == finance_repair_cases.as_json(built), (
        "rebuild with: python -m evals.repair_cases --pack finance --write"
    )


def test_every_case_has_an_error_to_repair_and_a_fault_a_parse_can_fix(built):
    assert built
    assert all(c.errors for c in built)
    assert not {c.fault for c in built} & set(finance_repair_cases.NOT_REPAIRABLE)
    assert len({c.id for c in built}) == len(built)
    # The arithmetic and the GSTIN checks are both among what is repaired.
    errors = {e for c in built for e in c.errors}
    assert {"grand_total", "gstin"} <= errors, errors


def test_a_right_repair_leaves_no_error_in_any_case(built):
    """The parse as the page prints it, which a right repair gives back."""
    for doc_id in {c.doc_id for c in built}:
        findings = outcome(clean_case(doc_id)).findings
        assert not [f for f in findings if f.severity is Severity.ERROR], doc_id


def test_a_case_misreads_the_parse_alone(built):
    c = one_page(built, "tax_amount_off")
    case = finance_repair_cases.case_parse(c.id)
    clean = clean_case(c.doc_id)
    assert case.pages == clean.pages  # the page prints the key's value
    assert case.parse != parse_of(answer_key(c.doc_id))


def test_core_takes_one_case_of_each_fault_from_the_test_split(built):
    core = [c for c in built if c.subset == "core"]
    assert {c.split for c in core} == {"test"}
    assert len(core) == len({c.fault for c in core})
    assert {c.fault for c in core} == {c.fault for c in built if c.split == "test"}
    cases = finance_repair_cases.load()
    assert len(finance_repair_cases.in_subset(cases, "all")) == len(cases)


def test_a_changed_fault_is_refused(built, monkeypatch):
    c = built[0]
    cases = finance_repair_cases.load()
    stale = c.__class__(**{**cases[c.id].__dict__, "fingerprint": "sha256:0"})
    monkeypatch.setattr(finance_repair_cases, "load", lambda *a: {**cases, c.id: stale})
    with pytest.raises(ValueError, match="rebuild"):
        finance_repair_cases.case_parse(c.id)


def test_the_cases_listing_dispatches_the_finance_pack(capsys):
    assert repair_cases.main(["--pack", "finance"]) == 0
    assert "cases; core" in capsys.readouterr().out


def test_a_parse_cut_by_page_merges_back_to_itself():
    for doc_id in documents():
        case = clean_case(doc_id)
        if case.parse is None:
            continue
        plan = parts.plan(case.pages)
        pieces = finance_repair.split_parse(case.parse, plan)
        assert len(pieces) == len(plan)
        assert parts.merge(pieces) == case.parse, doc_id


# -------------------------------------------------------------------
# The runner
# -------------------------------------------------------------------
def test_a_replay_with_no_cassettes_says_so_and_passes(tmp_path, capsys):
    argv = ["--pack", "finance", "--replay", "--cassettes", str(tmp_path / "none")]
    assert repair.main(argv) == 0
    assert "finance repair: no cassettes yet" in capsys.readouterr().out


def test_an_unknown_pack_is_refused():
    assert repair.main(["--pack", "nonsense", "--replay"]) == 2


@pytest.fixture
def test_database(db, monkeypatch):
    """The test database stands in for the eval runner's own."""
    from db_rows import add_account

    class TestDatabase:
        user_id = add_account(db)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(repair, "EvalDatabase", TestDatabase)


def clean_reply(case_id: str) -> str:
    doc_id = finance_repair_cases.load()[case_id].doc_id
    return parse_of(answer_key(doc_id)).model_dump_json()


def wrong_reply(case_id: str) -> str:
    return finance_repair_cases.case_parse(case_id).parse.model_dump_json()


def args(tmp_path, case_id, out, *more):
    return ["--pack", "finance", "--model", PRIMARY, "--cases", case_id,
            "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / out),
            *more]  # fmt: skip


def report_of(path) -> dict:
    return json.loads((path / "report.json").read_text(encoding="utf-8"))


def results(report) -> list[dict]:
    out = []
    for c in report["results"]:
        c = {k: v for k, v in c.items() if k not in ("seconds", "calls")}
        c["log"] = [{k: v for k, v in x.items() if k != "seconds"} for x in c["log"]]
        out.append(c)
    return out


@pytest.mark.db
def test_a_live_run_records_and_a_replay_gives_the_same_report(
    test_database, model_client, built, tmp_path
):
    case = one_page(built, "tax_amount_off").id
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [
        clean_reply(case),  # fixed: the first repair fixes it
        ToolReply(("get_lines", {"page": 1, "first": 1, "last": 5})),
        clean_reply(case),  # tools: a read, then the fix
    ]
    assert repair.main([*args(tmp_path, case, "live", "--live"), "--no-history"]) == 0
    report = report_of(tmp_path / "live")
    assert report["pack"] == "finance"
    rows = report["models"][PRIMARY]["rows"]
    assert rows["fixed"]["repaired"]["hits"] == rows["tools"]["repaired"]["hits"] == 1
    assert rows["fixed"]["unsafe_before"] == 1 and rows["fixed"]["unsafe_after"] == 0
    assert rows["tools"]["tools"]["by_tool"] == {"get_lines": 1}
    calls = len(model_client.calls)
    assert calls == 3
    assert sorted(p.parent.parent.name for p in (tmp_path / "c").rglob("*.json")) == [
        "fixed", "tools"
    ]  # fmt: skip

    assert repair.main(args(tmp_path, case, "replay", "--replay")) == 0
    assert len(model_client.calls) == calls  # no model call
    assert results(report_of(tmp_path / "replay")) == results(report)

    # Live again: answered from the recording, with no model call.
    assert repair.main([*args(tmp_path, case, "again", "--live"), "--no-history"]) == 0
    assert len(model_client.calls) == calls
    again = report_of(tmp_path / "again")
    assert results(again) == results(report)
    assert again["calls"] == {"live": 0, "reused": 3}


@pytest.mark.db
def test_a_fault_the_model_keeps_is_not_repaired(
    test_database, model_client, built, tmp_path
):
    case = one_page(built, "gstin_misread").id
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [wrong_reply(case), wrong_reply(case)]
    more = ("--live", "--variant", "fixed", "--no-history")
    assert repair.main(args(tmp_path, case, "r", *more)) == 0
    (result,) = report_of(tmp_path / "r")["results"]
    assert result["repaired"] is False and result["repairs"] == 2
    assert result["stopped_at"] == "fallback"
    assert result["errors_after"] == result["errors_before"] > 0
    assert result["unsafe_after"] == result["unsafe_before"] == 1


@pytest.mark.db
def test_a_killed_repair_run_resumes_to_the_same_results(
    test_database, model_client, built, tmp_path, capsys
):
    one, two = one_page(built, "tax_amount_off"), one_page(built, "gstin_misread")
    both = f"{one.id},{two.id}"
    model_client.digests[PRIMARY] = "sha256:abc"
    more = ("--live", "--variant", "fixed", "--no-history")
    model_client.replies[PRIMARY] = [clean_reply(one.id), clean_reply(two.id)]
    assert repair.main(args(tmp_path, both, "whole", *more, "--label", "whole")) == 0

    class Killed(BaseException):
        pass

    model_client.replies[PRIMARY] = [clean_reply(one.id), Killed()]
    with pytest.raises(Killed):
        repair.main(args(tmp_path, both, "cut", *more, "--label", "cut", "--fresh"))
    model_client.replies[PRIMARY] = [clean_reply(two.id)]
    resume = ("--resume", "cut", "--fresh")
    assert repair.main(args(tmp_path, both, "cut", *more, *resume)) == 0
    assert "resuming cut: 1 of 2 units done" in capsys.readouterr().out
    assert results(report_of(tmp_path / "cut")) == results(
        report_of(tmp_path / "whole")
    )
