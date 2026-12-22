"""
The replay baseline (evals/replay_baseline.py): a replay's counts must be
exactly the committed ones, for both packs and every model.
"""

import copy
import json

import pytest

import llm
from evals import finance_run, replay_baseline, selfcheck
from evals.keys import manifest
from evals.report import build_report

FINANCE_REPORT = finance_run.REPORTS_DIR / "2026-12-12-finance-e2e-3" / "report.json"


@pytest.fixture(scope="module")
def reports() -> dict:
    """A medical report (the self-check's) and a committed finance one."""
    return {
        "medical": build_report(
            "self-check",
            [selfcheck.selfcheck_run()],
            manifest(),
            outcomes={selfcheck.LABEL: selfcheck.selfcheck_outcomes()},
        ),
        "finance": json.loads(FINANCE_REPORT.read_text(encoding="utf-8")),
    }


@pytest.fixture
def out(tmp_path, reports, monkeypatch):
    """verify_recordings' output folder, with these reports as the baseline."""
    monkeypatch.setattr(replay_baseline, "BASELINE", tmp_path / "baseline.json")
    for pack, report in reports.items():
        (tmp_path / f"{pack}-e2e").mkdir()
        write(tmp_path, pack, report)
    assert replay_baseline.main([str(tmp_path), "--write"]) == 0
    return tmp_path


def write(out, pack, report):
    path = out / f"{pack}-e2e" / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")


def test_the_same_scores_pass(out, capsys):
    assert replay_baseline.check(out) == 0
    assert "every count is the same" in capsys.readouterr().out


def test_one_more_unsafe_error_fails_and_is_named(out, reports, capsys):
    worse = copy.deepcopy(reports["medical"])
    worse["models"][selfcheck.LABEL]["summary"]["unsafe"] += 1
    write(out, "medical", worse)
    assert replay_baseline.check(out) == 1
    said = capsys.readouterr().err
    assert f"medical {selfcheck.LABEL}: unsafe_errors 0 -> 1 (WORSE)" in said
    assert "--write" in said


def test_one_lost_field_of_the_second_model_in_the_finance_pack_fails(
    out, reports, capsys
):
    worse = copy.deepcopy(reports["finance"])
    fields = worse["models"]["gemma4:e2b"]["summary"]["fields"]
    fields["hits"] -= 1
    write(out, "finance", worse)
    assert replay_baseline.check(out) == 1
    assert "finance gemma4:e2b: fields_right" in capsys.readouterr().err


def test_a_better_score_fails_until_it_is_the_baseline(out, reports, capsys):
    better = copy.deepcopy(reports["finance"])
    better["models"]["qwen3.5:4b"]["summary"]["fields_extra"] -= 1
    write(out, "finance", better)
    assert replay_baseline.check(out) == 1
    assert "fields_extra 1 -> 0 (better)" in capsys.readouterr().err
    assert replay_baseline.main([str(out), "--write"]) == 0
    assert replay_baseline.check(out) == 0


def test_a_missing_model_or_pack_and_other_documents_fail(reports):
    base = replay_baseline.counts_of(reports)
    fewer = copy.deepcopy(base)
    del fewer["finance"]["gemma4:e2b"]
    assert replay_baseline.differences(base, fewer) == [
        "finance gemma4:e2b: not in the replay"
    ]
    assert replay_baseline.differences(base, {"medical": base["medical"]})
    assert replay_baseline.differences({}, base)
    other = copy.deepcopy(base)
    other["finance"]["qwen3.5:4b"]["fields_expected"] += 1
    (line,) = replay_baseline.differences(base, other)
    assert "not the same measure" in line


def test_every_count_says_which_way_is_worse(reports):
    for models in replay_baseline.counts_of(reports).values():
        for counts in models.values():
            unnamed = counts.keys() - replay_baseline.MORE_IS_BETTER.keys()
            assert all(n == "documents" or n.endswith("_expected") for n in unnamed)


def test_the_committed_baseline_holds_both_packs_and_models():
    baseline = replay_baseline.load()
    assert baseline.keys() == set(replay_baseline.PACKS)
    for models in baseline.values():
        assert models.keys() == {llm.PRIMARY_MODEL, llm.FALLBACK_MODEL}
