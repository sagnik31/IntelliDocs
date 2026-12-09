"""
The replayed evals' routing check (evals/routing_replay_check.py): every
recorded medical unit routed by rule, in the document eval's report and
the injection eval's.
"""

import json

from evals import routing_replay_check as check

RULE = {"domain": "medical", "decided_by": "rule"}


def run_report(*routes) -> dict:
    rows = [{"document": f"d{n:02}", "route": r} for n, r in enumerate(routes, 1)]
    return {"models": {"m1": {"routing": {"documents": rows}}}}


def injection_report(*routes) -> dict:
    rows = [{"id": f"j{n:02}", "route": r} for n, r in enumerate(routes, 1)]
    return {"models": {"m1": {"documents": rows}}}


def test_every_unit_routed_by_rule_passes():
    assert check.problems(run_report(RULE, RULE)) == []
    assert check.problems(injection_report(RULE)) == []


def test_a_unit_the_embedding_model_routed_fails():
    planted = {"domain": "medical", "decided_by": "model"}
    assert check.problems(run_report(RULE, planted)) == ["m1 d02: medical by model"]


def test_a_unit_routed_elsewhere_left_undecided_or_named_by_the_eval_fails():
    report = run_report(
        {"domain": "finance", "decided_by": "rule"},
        {"domain": "undecided", "decided_by": "rule"},
        {"domain": "medical", "decided_by": "user"},
        None,
    )
    assert check.problems(report) == [
        "m1 d01: finance by rule",
        "m1 d02: undecided by rule",
        "m1 d03: medical by user",
        "m1 d04: no route",
    ]


def test_a_report_with_no_unit_fails():
    assert check.problems({"models": {}}) == ["no unit in the report"]
    assert check.problems(run_report()) == ["no unit in the report"]


def test_main_reads_reports_and_folders(tmp_path, capsys):
    good = tmp_path / "good"
    good.mkdir()
    (good / "report.json").write_text(json.dumps(run_report(RULE)))
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(injection_report({"domain": "medical",
                                                "decided_by": "model"})))  # fmt: skip
    assert check.main([str(good)]) == 0
    assert check.main([str(good), str(bad)]) == 1
    assert "m1 j01: medical by model" in capsys.readouterr().out
    assert check.main([str(tmp_path / "missing.json")]) == 2
