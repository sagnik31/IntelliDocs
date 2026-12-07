"""
The finance pack's overview eval (evals/finance_overview.py) with the fake
model, and its fault check (evals/overview_faultcheck.py) against its
committed baseline.
"""

import json

import llm
from domains.finance.summary.facts import money
from evals import finance_overview, overview, overview_faultcheck


def test_a_folder_unit_scores_a_shown_overview(model_client):
    facts = finance_overview.folder_facts("sharma")
    top = facts.by_vendor[0]
    model_client.replies[llm.PRIMARY_MODEL] = [
        f"The invoices total {money(facts.total.total)}. {top.label}"
        f" has the largest total, {money(top.total)}."
    ]
    unit = finance_overview.run_one("sharma", "prompt")
    assert unit["outcome"] == "shown"
    assert unit["names_top_vendor"] and unit["gives_total"]
    row = finance_overview.model_row([unit])
    assert row["shown"]["hits"] == 1


def test_a_rejected_overview_scores_nothing_named(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = ["Spending is excessive."] * 2
    unit = finance_overview.run_one("home", "prompt")
    assert unit["outcome"] == "rejected" and unit["unknown_words"] == 1
    assert finance_overview.model_row([unit])["shown"]["hits"] == 0


def test_replay_without_cassettes_says_so_and_passes(tmp_path, capsys):
    assert (
        overview.main(["--pack", "finance", "--replay", "--cassettes", str(tmp_path)])
        == 0
    )
    assert "no cassettes yet" in capsys.readouterr().out


def test_an_unknown_pack_is_refused():
    assert overview.main(["--pack", "legal", "--replay"]) == 2


def test_the_overview_fault_check_meets_its_baseline():
    result = overview_faultcheck.run()
    baseline = json.loads(overview_faultcheck.BASELINE.read_text(encoding="utf-8"))
    assert result.clean and not result.clean_failed
    assert overview_faultcheck.gate(result, baseline, overview_faultcheck.FAULTS) == []
    assert set(baseline) == set(overview_faultcheck.FAULTS)


def test_the_overview_fault_check_is_for_the_finance_pack_only(capsys):
    assert overview_faultcheck.main(["--pack", "medical"]) == 2
