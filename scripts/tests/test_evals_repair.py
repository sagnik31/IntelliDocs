"""
The repair eval: its cases (evals/repair_cases.py) and its runner and
report (evals/repair.py), with the fake model client.
"""

import json

import pytest
from conftest import ToolReply

import llm
from evals import history, repair, repair_cases
from evals.keys import answer_key, parse_of
from evals.repair import CaseResult, summarise, verdict

PRIMARY = llm.PRIMARY_MODEL
CASE = "d04-date_swap-1"  # one part: one reply per repair


# -------------------------------------------------------------------
# The cases
# -------------------------------------------------------------------
@pytest.fixture(autouse=True)
def own_history(tmp_path, monkeypatch):
    # A replay expects the model build of the latest live run in the
    # history; the committed history's real digests are not the fake
    # model's, so each test has its own, empty history.
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")


@pytest.fixture(scope="module")
def built():
    return repair_cases.build()


def test_the_committed_cases_are_in_step_with_the_dataset_and_faults(built):
    committed = repair_cases.CASES_FILE.read_text(encoding="utf-8")
    assert committed == repair_cases.as_json(built), (
        "rebuild with: python -m evals.repair_cases --write"
    )


def test_every_case_has_an_error_to_repair_and_a_fault_a_parse_can_fix(built):
    assert built
    assert all(c.errors for c in built)
    assert not {c.fault for c in built} & set(repair_cases.NOT_REPAIRABLE)
    assert len({c.id for c in built}) == len(built)


def test_core_and_extended_take_one_case_of_each_fault_from_their_split(built):
    faults = {c.fault for c in built}
    for subset, split in (("core", "test"), ("extended", "held_out")):
        chosen = [c for c in built if c.subset == subset]
        assert {c.split for c in chosen} == {split}
        assert len(chosen) == len({c.fault for c in chosen})
        assert {c.fault for c in chosen} <= faults
    core = [c for c in built if c.subset == "core"]
    assert len({c.doc_id for c in core}) > len(core) // 2  # spread over documents


def test_subsets_nest():
    cases = repair_cases.load()
    core = repair_cases.in_subset(cases, "core")
    extended = repair_cases.in_subset(cases, "extended")
    assert set(map(id, core)) <= set(map(id, extended))
    assert len(repair_cases.in_subset(cases, "all")) == len(cases)
    with pytest.raises(ValueError):
        repair_cases.in_subset(cases, "some")


def test_a_case_is_rebuilt_with_its_fault():
    case = repair_cases.case_parse(CASE)
    clean = parse_of(answer_key("d04"))
    assert case.parse != clean
    assert case.doc_id == "d04"


def test_a_changed_fault_is_refused(monkeypatch):
    cases = repair_cases.load()
    stale = cases[CASE].__class__(**{**cases[CASE].__dict__, "fingerprint": "sha256:0"})
    monkeypatch.setattr(repair_cases, "load", lambda *a: {**cases, CASE: stale})
    with pytest.raises(ValueError, match="rebuild"):
        repair_cases.case_parse(CASE)


# -------------------------------------------------------------------
# Rows and the verdict (no database)
# -------------------------------------------------------------------
def result(
    variant, repaired=True, repairs=1, unsafe=0, seconds=10.0, model_seconds=None,
    **tools,
):  # fmt: skip
    log = {
        "variant": variant, "model_calls": 1, "prompt_tokens": 100,
        "completion_tokens": 50, "seconds": seconds, "turns": 1, "by_tool": {},
        "fix_turn": None, "tool_calls": 0, "malformed": 0, "unknown_tool": 0,
        "not_found": 0, "inexact_types": 0, "over_limit": 0, **tools,
    }  # fmt: skip
    return CaseResult(
        case="c", fault="digit_swap", split="test", model=PRIMARY, variant=variant,
        repaired=repaired, repairs=repairs, unsafe_after=unsafe, seconds=seconds,
        log=[log] * repairs,
        model_seconds=seconds * repairs if model_seconds is None else model_seconds,
    )  # fmt: skip


def test_a_row_counts_repairs_tokens_and_seconds_per_repair():
    row = summarise([result("fixed"), result("fixed", repaired=False, repairs=2)])
    assert row["cases"] == 2 and row["repaired"]["hits"] == 1
    assert row["repaired_first_try"] == 1
    assert row["repairs"] == 3 and row["repairs_per_case"] == 1.5
    assert row["tokens_per_repair"] == 150 and row["seconds_per_repair"] == 10.0
    assert row["model_seconds_per_repair"] == 10.0
    assert "tools" not in row


def test_a_tool_row_counts_its_calls():
    calls = {
        "tool_calls": 2,
        "malformed": 1,
        "by_tool": {"get_lines": 2},
        "fix_turn": "reading",
    }
    row = summarise([result("tools", **calls)])
    tools = row["tools"]
    assert tools["tool_calls"] == 2 and tools["malformed"] == 1
    assert tools["well_formed_rate"] == 0.5
    assert tools["by_tool"] == {"get_lines": 2}
    assert tools["fix_in_reading_turn"] == 1


def compare(fixed: dict, tools: dict) -> dict:
    """The verdict on one fixed and one tool case; the tool case made a call
    unless it says otherwise."""
    tools = {"tool_calls": 1, **tools}
    rows = {
        "fixed": summarise([result("fixed", **fixed)]),
        "tools": summarise([result("tools", **tools)]),
    }
    return verdict(rows)


def test_without_a_tool_call_the_tool_repair_never_counts():
    said = compare(dict(unsafe=2, repaired=False), dict(tool_calls=0, seconds=5.0))
    assert said == {
        "supports": "fixed",
        "why": ["the model made no tool call in the tools variant"],
    }


def test_fewer_unsafe_errors_win_over_fewer_repaired_and_slower():
    said = compare(dict(unsafe=2), dict(unsafe=1, repaired=False, seconds=20.0))
    assert said["supports"] == "tools"
    assert said["why"] == ["tools left fewer unsafe errors (1 vs 2)"]


def test_more_unsafe_errors_lose_whatever_else():
    said = compare(dict(repaired=False, seconds=20.0), dict(unsafe=1, seconds=5.0))
    assert said["supports"] == "fixed"
    assert said["why"] == ["tools left more unsafe errors (1 vs 0)"]


def test_on_equal_unsafe_errors_more_repaired_wins_even_if_slower():
    said = compare(dict(unsafe=1, repaired=False), dict(unsafe=1, seconds=20.0))
    assert said["supports"] == "tools"
    assert said["why"] == [
        "as many unsafe errors (1); tools repaired more cases (1 vs 0)"
    ]


def test_on_equal_unsafe_errors_fewer_repaired_loses():
    said = compare(dict(), dict(repaired=False, seconds=5.0))
    assert said["supports"] == "fixed"
    assert "tools repaired fewer cases (0 vs 1)" in said["why"][0]


def test_on_equal_unsafe_and_repaired_the_slower_tool_repair_loses():
    said = compare(dict(), dict(seconds=11.0))
    assert said["supports"] == "fixed"
    assert said["why"] == [
        "as many unsafe errors (0) and cases repaired (1); tools were slower per "
        "repair (11.0 vs 10.0 model seconds)"
    ]


def test_on_equal_everything_the_tool_repair_is_supported():
    said = compare(dict(), dict())
    assert said["supports"] == "tools"
    assert "tools not slower per repair (10.0 vs 10.0 model seconds)" in said["why"][0]


@pytest.mark.parametrize(
    "wall, model, supports",
    [
        (5.0, 11.0, "fixed"),  # faster by the clock, slower in model time
        (11.0, 5.0, "tools"),  # slower by the clock, faster in model time
    ],
)
def test_the_verdict_compares_recorded_model_seconds_not_the_clock(
    wall, model, supports
):
    said = compare(dict(), dict(seconds=wall, model_seconds=model))
    assert said["supports"] == supports
    assert "model seconds" in said["why"][0]


def test_a_row_without_model_seconds_is_compared_by_the_clock():
    fixed = result("fixed")
    fixed.model_seconds = None
    rows = {
        "fixed": summarise([fixed]),
        "tools": summarise([result("tools", seconds=11.0, tool_calls=1)]),
    }
    assert rows["fixed"]["model_seconds_per_repair"] is None
    said = verdict(rows)
    assert said["supports"] == "fixed" and "by the clock" in said["why"][0]


def test_model_time_is_a_counting_clients_elapsed():
    from types import SimpleNamespace

    from evals.repair import model_time

    assert model_time(SimpleNamespace(elapsed=2.5)) == 2.5
    assert model_time(object()) is None


def test_without_both_variants_the_verdict_is_the_fixed_one():
    said = verdict({"tools": summarise([result("tools", tool_calls=1)])})
    assert said == {"supports": "fixed", "why": ["both variants are needed to compare"]}


# -------------------------------------------------------------------
# The runner, through the graph's nodes (database)
# -------------------------------------------------------------------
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


def clean_reply() -> str:
    return parse_of(answer_key("d04")).model_dump_json()


def wrong_reply() -> str:
    return repair_cases.case_parse(CASE).parse.model_dump_json()


@pytest.mark.db
def test_a_live_run_records_and_a_replay_gives_the_same_report(
    test_database, model_client, tmp_path
):
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [
        clean_reply(),  # fixed: the first repair fixes it
        ToolReply(("get_lines", {"page": 1, "first": 1, "last": 5})),
        clean_reply(),  # tools: a read, then the fix
    ]
    live = tmp_path / "live"
    args = ["--model", PRIMARY, "--cases", CASE, "--cassettes", str(tmp_path / "c")]
    assert repair.main(["--live", *args, "--out", str(live), "--no-history"]) == 0
    report = json.loads((live / "report.json").read_text(encoding="utf-8"))
    rows = report["models"][PRIMARY]["rows"]
    assert rows["fixed"]["repaired"]["hits"] == rows["tools"]["repaired"]["hits"] == 1
    assert rows["fixed"]["unsafe_after"] == 0
    assert rows["tools"]["tools"]["by_tool"] == {"get_lines": 1}
    assert rows["tools"]["repairs"] == 1
    calls = len(model_client.calls)
    assert calls == 3

    out = tmp_path / "replay"
    assert repair.main(["--replay", *args, "--out", str(out)]) == 0
    replayed = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert len(model_client.calls) == calls  # no model call

    def strip(r):
        return [
            {k: v for k, v in c.items() if k not in ("seconds", "calls")}
            for c in r["results"]
        ]

    for r in (report, replayed):
        for c in r["results"]:
            c["log"] = [
                {k: v for k, v in x.items() if k != "seconds"} for x in c["log"]
            ]
    assert strip(replayed) == strip(report)
    # The model seconds are the recorded ones, so the replay's verdict is the
    # live run's, whatever either took by the clock.
    assert all(c["model_seconds"] is not None for c in report["results"])
    assert [c["model_seconds"] for c in replayed["results"]] == [
        c["model_seconds"] for c in report["results"]
    ]
    assert (
        replayed["models"][PRIMARY]["verdict"] == report["models"][PRIMARY]["verdict"]
    )
    assert [c["calls"] for c in report["results"]] == [
        {"live": 1, "reused": 0},
        {"live": 2, "reused": 0},
    ]
    assert all(c["calls"] is None for c in replayed["results"])

    # Live again: every request was recorded, so none reaches the model, and
    # the run gives the same results.
    again = tmp_path / "again"
    assert repair.main(["--live", *args, "--out", str(again), "--no-history"]) == 0
    assert len(model_client.calls) == calls
    reused = json.loads((again / "report.json").read_text(encoding="utf-8"))
    for c in reused["results"]:
        c["log"] = [{k: v for k, v in x.items() if k != "seconds"} for x in c["log"]]
    assert strip(reused) == strip(report)
    assert reused["models"][PRIMARY]["verdict"] == report["models"][PRIMARY]["verdict"]
    assert reused["calls"] == {"live": 0, "reused": 3}
    assert "0 live, 3 reused" in (again / "report.md").read_text(encoding="utf-8")


@pytest.mark.db
def test_a_fault_the_model_keeps_uses_the_attempts_and_is_not_repaired(
    test_database, model_client, tmp_path
):
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [wrong_reply(), wrong_reply()]
    out = tmp_path / "r"
    assert repair.main([
        "--live", "--model", PRIMARY, "--cases", CASE, "--variant", "fixed",
        "--cassettes", str(tmp_path / "c"), "--out", str(out), "--no-history",
    ]) == 0  # fmt: skip
    (case,) = json.loads((out / "report.json").read_text(encoding="utf-8"))["results"]
    assert case["repaired"] is False and case["repairs"] == 2
    assert case["stopped_at"] == "fallback"  # where the graph would go next
    assert case["errors_after"] == case["errors_before"] > 0


def worse_reply() -> str:
    """The case's fault and a second one: a dose not on its line."""
    reply = json.loads(wrong_reply())
    reply["medicines"][0]["dose"] = "7 tab"
    return json.dumps(reply)


@pytest.mark.db
def test_a_repair_that_adds_errors_leaves_the_case_as_it_was(
    test_database, model_client, tmp_path
):
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [worse_reply(), worse_reply()]
    out = tmp_path / "r"
    assert repair.main([
        "--live", "--model", PRIMARY, "--cases", CASE, "--variant", "fixed",
        "--cassettes", str(tmp_path / "c"), "--out", str(out), "--no-history",
    ]) == 0  # fmt: skip
    (case,) = json.loads((out / "report.json").read_text(encoding="utf-8"))["results"]
    assert case["repaired"] is False and case["repairs"] == 2
    # The document keeps its first parse, not the worse repair.
    assert case["errors_after"] == case["errors_before"] > 0
    assert case["unsafe_after"] == case["unsafe_before"]


class Killed(BaseException):
    """Stands in for the process being killed mid-case."""


def _results(path) -> list[dict]:
    report = json.loads((path / "report.json").read_text(encoding="utf-8"))
    out = []
    for c in report["results"]:
        c = {k: v for k, v in c.items() if k != "seconds"}
        c["log"] = [{k: v for k, v in x.items() if k != "seconds"} for x in c["log"]]
        out.append(c)
    return out


@pytest.mark.db
def test_a_killed_repair_run_resumes_to_the_same_results(
    test_database, model_client, tmp_path, capsys
):
    model_client.digests[PRIMARY] = "sha256:abc"
    two = f"{CASE},d04-strength_shift-1"

    def args(out, *more):
        return ["--live", "--model", PRIMARY, "--cases", two, "--variant", "fixed",
                "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / out),
                "--no-history", *more]  # fmt: skip

    model_client.replies[PRIMARY] = [clean_reply(), clean_reply()]
    assert repair.main(args("whole", "--label", "whole")) == 0
    model_client.replies[PRIMARY] = [clean_reply(), Killed()]
    with pytest.raises(Killed):
        repair.main(args("cut", "--label", "cut", "--fresh"))
    model_client.replies[PRIMARY] = [clean_reply()]
    assert repair.main(args("cut", "--resume", "cut", "--fresh")) == 0
    assert "resuming cut: 1 of 2 units done" in capsys.readouterr().out
    assert _results(tmp_path / "cut") == _results(tmp_path / "whole")


@pytest.mark.db
def test_an_outage_stops_the_repair_run(test_database, model_client, tmp_path, capsys):
    model_client.digests[PRIMARY] = "sha256:abc"
    model_client.replies[PRIMARY] = [ConnectionError("refused")]
    model_client.replies[llm.FALLBACK_MODEL] = [ConnectionError("refused")]
    code = repair.main([
        "--live", "--model", PRIMARY, "--cases", CASE, "--variant", "fixed",
        "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / "r"),
        "--no-history",
    ])  # fmt: skip
    assert code == 3 and "STOPPED" in capsys.readouterr().err
    assert not (tmp_path / "r").exists()
