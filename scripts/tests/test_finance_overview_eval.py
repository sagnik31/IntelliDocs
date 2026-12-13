"""
The finance pack's overview eval (evals/finance_overview.py) with the fake
model, and its fault check (evals/overview_faultcheck.py) against its
committed baseline.
"""

import json

import pytest

import llm
from domains.finance.summary.facts import money
from evals import finance_overview, history, overview, overview_faultcheck, progress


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


def test_a_folder_overview_cut_at_its_token_cap_is_scored(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [("The invoices total", "length")]
    unit = finance_overview.run_one("home", "prompt")
    assert unit["outcome"] == "capped"
    assert finance_overview.model_row([unit])["capped"] == 1


def test_no_model_answering_a_folder_overview_stops_the_run(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [ConnectionError("refused")]
    with pytest.raises(progress.RunStopped):
        finance_overview.run_one("home", "prompt")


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


@pytest.fixture
def places(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")
    monkeypatch.setattr(progress, "RESULTS_DIR", tmp_path / "results")
    return tmp_path


def run_args(places, mode, label, *extra):
    return ["--pack", "finance", mode, "--model", llm.PRIMARY_MODEL,
            "--folders", "sharma", "--cassettes", str(places / "c"),
            "--out", str(places / label), "--label", label, *extra]  # fmt: skip


def shown_overview() -> str:
    facts = finance_overview.folder_facts("sharma")
    top = facts.by_vendor[0]
    return (
        f"The invoices total {money(facts.total.total)}. {top.label}"
        f" has the largest total, {money(top.total)}."
    )


def report_at(path) -> dict:
    return json.loads((path / "report.json").read_text(encoding="utf-8"))


def test_a_live_run_again_reuses_every_recorded_reply(places, model_client):
    model = llm.PRIMARY_MODEL
    model_client.digests[model] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    model_client.replies[model] = [shown_overview()]
    assert overview.main(run_args(places, "--live", "live")) == 0
    assert report_at(places / "live")["calls"] == {"live": 1, "reused": 0}
    calls = len(model_client.calls)

    assert overview.main(run_args(places, "--live", "again")) == 0
    assert len(model_client.calls) == calls
    again = report_at(places / "again")
    assert again["calls"] == {"live": 0, "reused": 1} and again["fresh"] is False
    first = report_at(places / "live")["models"][model]["units"][0]
    unit = again["models"][model]["units"][0]
    assert unit["outcome"] == first["outcome"] == "shown"
    assert unit["text"] == first["text"]

    model_client.replies[model] = [shown_overview()]
    assert overview.main(run_args(places, "--live", "cold", "--fresh")) == 0
    assert len(model_client.calls) == calls + 1
    assert report_at(places / "cold")["calls"] == {"live": 1, "reused": 0}


def test_fresh_is_for_a_live_run_only_in_finance_too(places):
    with pytest.raises(SystemExit) as e:
        overview.main(run_args(places, "--replay", "r", "--fresh"))
    assert e.value.code == 2
