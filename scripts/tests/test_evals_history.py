"""
The results history (evals/history.py) and the gate between two runs
(evals/compare.py), on the self-check report so no model is needed.
"""

import copy
import json

import pytest

from evals import compare, history, progress, selfcheck
from evals.keys import manifest
from evals.report import build_report, write_report


@pytest.fixture(scope="module")
def report() -> dict:
    return build_report(
        "self-check",
        [selfcheck.selfcheck_run()],
        manifest(),
        outcomes={selfcheck.LABEL: selfcheck.selfcheck_outcomes()},
    )


@pytest.fixture(scope="module")
def entry(report) -> dict:
    return history.entry(report, mode="live", digests={"m": "sha256:1"})


# -------------------------------------------------------------------
# History
# -------------------------------------------------------------------
def test_an_entry_records_what_produced_it(entry):
    assert entry["mode"] == "live"
    assert entry["digests"] == {"m": "sha256:1"}
    assert entry["generation_options"]["seed"] == 0
    assert entry["generation_options"]["temperature"] == 0
    assert set(entry["prompts"]) >= {"extract_page", "parse_lab_report"}
    assert all(len(h) == 64 for h in entry["prompts"].values())
    assert entry["code"] is None or len(entry["code"]["commit"]) == 40


def _fake_git(status: str):
    def git(*args):
        if args[:1] == ("status",):
            return status
        if args == ("rev-parse", "HEAD"):
            return "a" * 40 + "\n"
        return ""  # the top level and the diff

    return git


@pytest.mark.parametrize(
    "status, dirty",
    [
        ("", False),
        # A live run writes its own outputs before its entry.
        (" M scripts/evals/cassettes/qwen3.5_4b/d01.json\n"
         "?? scripts/evals/reports/2026-11-28-x/report.md\n"
         " M scripts/evals/history/2026-11-28-x.json\n", False),
        (" M scripts/src/evals/score.py\n", True),
        ("?? scripts/prompt/new.md\n", True),
    ],
)  # fmt: skip
def test_an_entry_is_dirty_only_for_changes_outside_the_eval_outputs(
    report, monkeypatch, status, dirty
):
    monkeypatch.setattr(progress, "_git", _fake_git(status))
    code = history.entry(report, mode="live")["code"]
    assert code == {"commit": "a" * 40, "dirty": dirty}


def test_an_entry_holds_counts_not_content(entry):
    m = entry["models"][selfcheck.LABEL]
    assert (m["field_f1"], m["unsafe"], m["clinical_items"]) == (1.0, 0, 204)
    assert m["routing"]["auto_verified"] == {"hits": 22, "total": 25}
    # 199 clinical items and the headers (dates) of the 22 verified documents
    assert m["routing"]["unsafe_in_verified"] == {"hits": 0, "total": 221}
    assert set(m["splits"]) == {"dev", "held_out", "test"}
    text = json.dumps(entry)
    assert "Fatima" not in text and "TSH" not in text


def test_entries_are_written_loaded_and_shown(entry, tmp_path):
    path = history.write_entry(entry, tmp_path)
    assert path.name.endswith("-self-check.json")
    assert history.load(tmp_path) == [entry]
    board = history.scoreboard(history.load(tmp_path))
    assert "| `answer keys` | 100.0% | 0/204 |" in board
    assert "22/25" in board


def test_an_entry_names_its_report_and_the_board_shows_it(report, tmp_path):
    data = history.entry(report, mode="live", report_path="reports/2026-11-12-live")
    assert data["report"] == "reports/2026-11-12-live"
    history.write_entry(data, tmp_path)
    assert "| reports/2026-11-12-live |" in history.scoreboard(history.load(tmp_path))


def test_a_run_name_has_its_day_once():
    assert history.run_name("baseline", "2026-11-12T10:00:00Z") == "2026-11-12-baseline"
    assert (
        history.run_name("2026-11-12-live", "2026-11-12T10:00:00Z") == "2026-11-12-live"
    )
    assert history.run_name("qwen / v2", "2026-11-12T10:00:00Z") == "2026-11-12-qwen-v2"


def test_a_report_can_be_read_as_an_entry(report, tmp_path):
    json_path, _ = write_report(report, tmp_path)
    read = history.read(json_path)
    assert read["models"] == history.entry(report, mode="x")["models"]


def test_anything_else_is_not_an_entry(tmp_path):
    path = tmp_path / "x.json"
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        history.read(path)


# -------------------------------------------------------------------
# Compare
# -------------------------------------------------------------------
def _model(e: dict) -> dict:
    return e["models"][selfcheck.LABEL]


def test_a_run_passes_against_itself(entry):
    assert all(c.ok for c in compare.compare(entry, entry))


def test_unsafe_errors_may_never_rise(entry):
    worse = copy.deepcopy(entry)
    _model(worse)["unsafe"] = 1
    failed = [c.metric for c in compare.compare(entry, worse) if not c.ok]
    assert failed == ["unsafe"]


def test_unsafe_errors_in_verified_documents_may_never_rise(entry):
    worse = copy.deepcopy(entry)
    _model(worse)["routing"]["unsafe_in_verified"]["hits"] = 1
    failed = [c.metric for c in compare.compare(entry, worse) if not c.ok]
    assert failed == ["unsafe_in_verified"]


def test_f1_may_fall_within_its_tolerance_only(entry):
    small, large = copy.deepcopy(entry), copy.deepcopy(entry)
    _model(small)["field_f1"] = 0.995
    _model(large)["field_f1"] = 0.98
    assert all(c.ok for c in compare.compare(entry, small))
    assert [c.metric for c in compare.compare(entry, large) if not c.ok] == ["field_f1"]


def test_routing_may_not_get_worse(entry):
    worse = copy.deepcopy(entry)
    _model(worse)["routing"]["end_state_right"]["hits"] = 16
    assert [c.metric for c in compare.compare(entry, worse) if not c.ok] == [
        "end_state_right"
    ]


def test_a_model_missing_from_the_second_run_fails(entry):
    other = copy.deepcopy(entry)
    other["models"] = {}
    (check,) = compare.compare(entry, other)
    assert not check.ok and check.rule == "missing in B"


def test_the_command_prints_the_table_and_exits_by_the_gate(entry, tmp_path, capsys):
    a = history.write_entry(entry, tmp_path / "a")
    worse = copy.deepcopy(entry)
    _model(worse)["unsafe"] = 2
    b = history.write_entry(worse, tmp_path / "b")
    assert compare.main([str(a), str(a)]) == 0
    assert compare.main([str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "**FAIL**" in out and "| unsafe | 0 | 2 | +2 |" in out


def test_runs_on_other_documents_are_not_comparable(entry, tmp_path, capsys):
    fewer = copy.deepcopy(entry)
    fewer["documents"][selfcheck.LABEL] = fewer["documents"][selfcheck.LABEL][1:]
    (why,) = compare.unlike(entry, fewer)
    assert "documents differ" in why and "only in A" in why
    a = history.write_entry(entry, tmp_path / "a")
    b = history.write_entry(fewer, tmp_path / "b")
    assert compare.main([str(a), str(b)]) == 2
    assert "not comparable" in capsys.readouterr().err


def test_runs_of_another_dataset_or_model_set_are_not_comparable(entry):
    other = copy.deepcopy(entry)
    other["dataset"] = "something else"
    assert any("dataset" in w for w in compare.unlike(entry, other))
    more = copy.deepcopy(entry)
    more["models"]["another"] = _model(more)
    more["documents"]["another"] = more["documents"][selfcheck.LABEL]
    assert any("models" in w for w in compare.unlike(entry, more))


def test_an_entry_lists_each_models_documents(entry, report):
    docs = entry["documents"][selfcheck.LABEL]
    assert docs == sorted(docs) and len(docs) == _model(entry)["documents"]


def test_runs_of_another_stage_are_not_comparable(entry):
    assert entry["stage"] == "e2e"
    vision = copy.deepcopy(entry)
    vision["stage"] = "vision"
    assert any("stage" in w for w in compare.unlike(entry, vision))
    # An entry from before the stages measured the whole pipeline.
    old = copy.deepcopy(entry)
    del old["stage"]
    assert compare.unlike(entry, old) == []


def test_the_latest_entry_of_a_stage_is_not_another_stage_s_of_the_same_day(
    tmp_path, entry
):
    for name, at, changes in (
        ("2026-11-22-suite-e2e", "2026-11-22T10:00:00+00:00", {}),
        ("2026-11-22-a-later-e2e", "2026-11-22T12:00:00+00:00", {}),
        ("2026-11-22-suite-reasoning", "2026-11-22T11:00:00+00:00",
         {"stage": "reasoning"}),
        ("2026-11-23-replayed", "2026-11-23T11:00:00+00:00", {"mode": "replay"}),
    ):  # fmt: skip
        data = {**entry, "stage": "e2e", "generated_at": at, **changes}
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    assert history.latest("e2e", tmp_path).stem == "2026-11-22-a-later-e2e"
    assert history.latest("reasoning", tmp_path).stem == "2026-11-22-suite-reasoning"
    assert history.latest("vision", tmp_path) is None


def test_the_committed_baseline_is_an_end_to_end_run():
    path = history.latest("e2e")
    assert path is not None and history.stage_of(history.read(path)) == "e2e"


# -------------------------------------------------------------------
# Tiers (docs/adr/0009-measured-evals.md)
# -------------------------------------------------------------------
def test_an_entry_names_its_tier(report):
    assert history.entry(report, mode="live")["tier"] is None
    tiered = history.entry({**report, "tier": "regression"}, mode="live")
    assert tiered["tier"] == "regression"


def test_the_latest_entry_can_be_of_some_tiers_only(tmp_path, entry):
    for name, at, tier in (
        ("old-full", "2026-11-22T10:00:00+00:00", None),
        ("regression", "2026-11-30T10:00:00+00:00", "regression"),
        ("heavy", "2026-12-01T10:00:00+00:00", "heavy"),
    ):
        data = {**entry, "generated_at": at, "tier": tier}
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    assert history.latest("e2e", tmp_path).stem == "heavy"
    wide = ["regression", "milestone", "untiered"]
    assert history.latest("e2e", tmp_path, tiers=wide).stem == "regression"
    assert history.latest("e2e", tmp_path, tiers=["untiered"]).stem == "old-full"
    assert history.latest("e2e", tmp_path, tiers=["milestone"]) is None


def test_the_scoreboard_shows_the_tier(entry):
    board = history.scoreboard([{**entry, "tier": "heavy"}])
    assert "| Tier |" in board and "| heavy |" in board


@pytest.fixture
def narrower(report, tmp_path):
    """A run of the report's first document only, and the report itself."""
    entry_docs = history.entry(report, mode="live")
    first = {**entry_docs}
    ids = entry_docs["documents"][selfcheck.LABEL][:1]
    first["documents"] = {selfcheck.LABEL: ids}
    first["models"] = {
        selfcheck.LABEL: history.restricted(report["models"][selfcheck.LABEL], ids)
    }
    a = history.write_entry(first, tmp_path / "a")
    b_dir = tmp_path / "b"
    write_report(report, b_dir)
    return a, b_dir / "report.json"


def test_with_subset_a_wider_run_is_compared_over_the_narrower_s_documents(
    narrower, capsys
):
    a, b = narrower
    assert compare.main([str(a), str(b)]) == 2
    assert compare.main([str(a), str(b), "--subset"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_with_subset_a_document_the_wider_run_missed_is_still_refused(
    narrower, report, tmp_path, capsys
):
    a, _ = narrower
    model = copy.deepcopy(report["models"][selfcheck.LABEL])
    model["documents"] = model["documents"][1:]
    missing = {**report, "models": {selfcheck.LABEL: model}}
    write_report(missing, tmp_path / "c")
    assert compare.main([str(a), str(tmp_path / "c" / "report.json"), "--subset"]) == 2
    assert "only in A" in capsys.readouterr().err
