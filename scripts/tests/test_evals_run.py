"""
The eval runner (evals/run.py): dataset documents through the real graph
with a recording client over the fake model, then the same run replayed
from the cassette, scored and routed.
"""

import json

import pytest

import llm
from dataset_records import key, parse_of
from db_rows import add_account
from evals import run as runner
from evals.cassettes import Cassette, CassetteMiss, RecordingClient, ReplayClient
from evals.keys import manifest
from evals.report import build_report
from pipeline import nodes

MODEL = llm.PRIMARY_MODEL


def replies_for(doc_id: str, doc_type: str) -> list[str]:
    pages = ["\n".join(p.lines) for p in key(doc_id).pages]
    return [
        *pages,
        json.dumps({"document_type": doc_type}),
        parse_of(key(doc_id)).model_dump_json(),
    ]


@pytest.fixture
def recorded(db, model_client):
    """d09 run once through the graph with its cassette recorded."""
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    cassette = Cassette()
    user = add_account(db)
    run, outcomes = runner.run_model(
        MODEL,
        ["d09"],
        user_id=user,
        client_for=lambda doc: RecordingClient(model_client, cassette),
    )
    return cassette, user, run, outcomes


ROUTED_BY_RULE = {"domain": "medical", "decided_by": "rule"}


def test_a_live_run_scores_and_routes_each_document(recorded):
    cassette, _, run, outcomes = recorded
    (result,) = run.documents
    assert result.record.all_fields.f1 == 1.0
    assert result.transcription.values.value == 1.0
    # The domain was left to the route step, which the rules decided.
    assert outcomes["d09"] == runner.Outcome(
        "checks_passed", [], "primary", route=ROUTED_BY_RULE
    )
    # One page, classify, parse: routing adds no model call.
    assert len(cassette.entries) == 3


def test_a_replay_gives_the_same_result_without_the_model(recorded, model_client):
    cassette, user, run, outcomes = recorded
    calls = len(model_client.calls)
    again, again_outcomes = runner.run_model(
        MODEL, ["d09"], user_id=user, client_for=lambda doc: ReplayClient(cassette)
    )
    assert len(model_client.calls) == calls
    assert again_outcomes == outcomes
    assert again.documents[0].record == run.documents[0].record


def test_a_replay_after_a_prompt_change_fails_with_re_record(recorded, monkeypatch):
    cassette, user, _, _ = recorded
    real = nodes.prompt
    monkeypatch.setattr(
        nodes, "prompt", lambda name: real(name) + ("\nNew rule." if name == "parse_lab_report" else "")
    )  # fmt: skip
    with pytest.raises(CassetteMiss, match="the prompt changed"):
        runner.run_model(
            MODEL, ["d09"], user_id=user, client_for=lambda d: ReplayClient(cassette)
        )


def test_the_runner_puts_the_models_and_today_back(recorded):
    assert llm._MODELS == {"primary": llm.PRIMARY_MODEL, "fallback": llm.FALLBACK_MODEL}
    assert nodes.today is not runner.TODAY


def test_a_failed_run_counts_everything_as_missed(db, model_client):
    # The fake model has no replies, so the first call raises.
    run, outcomes = runner.run_model(
        MODEL, ["d02"], user_id=add_account(db), client_for=lambda d: model_client
    )
    (result,) = run.documents
    assert result.record.type_got is None
    assert outcomes["d02"].end_state == "failed"
    assert outcomes["d02"].error == "AssertionError"


def test_the_other_model_runs_as_primary_with_the_first_as_fallback(db, model_client):
    other = llm.FALLBACK_MODEL
    model_client.replies[other] = replies_for("d09", "lab_report")
    run, outcomes = runner.run_model(
        other, ["d09"], user_id=add_account(db), client_for=lambda d: model_client
    )
    assert {c["model"] for c in model_client.calls} == {other}
    assert outcomes["d09"].record_model_role == "primary"
    assert run.model == other


def test_the_report_has_the_risk_coverage_line(recorded):
    _, _, run, outcomes = recorded
    report = build_report(
        "test", [run], manifest(),
        outcomes={MODEL: {d: o.__dict__ for d, o in outcomes.items()}},
    )  # fmt: skip
    routing = report["models"][MODEL]["routing"]
    assert routing["auto_verified"]["hits"] == 1
    assert routing["end_state_right"] == {
        **routing["end_state_right"],
        "hits": 1,
        "total": 1,
    }
    assert report["models"][MODEL]["splits"]["dev"]["documents"] == 1


# -------------------------------------------------------------------
# Command line pieces
# -------------------------------------------------------------------
def test_select_filters_by_split_and_refuses_unknown_ids():
    assert runner.select(None, "dev") == ["d02", "d09"]
    assert runner.select("d09,d01", "dev") == ["d09"]
    with pytest.raises(SystemExit, match="d99"):
        runner.select("d99", None)


def test_cassette_paths_are_per_model_and_document(tmp_path):
    path = runner.cassette_path("qwen3.5:4b", "d01", tmp_path)
    assert path == tmp_path / "qwen3.5_4b" / "d01.json"


def test_the_eval_database_is_never_intellidocs():
    with pytest.raises(ValueError):
        runner.EvalDatabase(name="intellidocs")


def test_replay_without_a_cassette_exits_with_re_record(tmp_path, monkeypatch, capsys):
    class NoDatabase:
        user_id = "u"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(runner, "EvalDatabase", NoDatabase)
    code = runner.main(["--replay", "--docs", "d09", "--cassettes", str(tmp_path),
                        "--model", MODEL, "--out", str(tmp_path / "out")])  # fmt: skip
    assert code == 2
    assert "re-record" in capsys.readouterr().err


class NoDatabase:
    user_id = "u"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


@pytest.fixture
def no_model_run(tmp_path, monkeypatch):
    """main() with the self-check standing in for the models, and scripts/evals
    moved to tmp_path, so its report and history land there."""
    from evals import history, selfcheck

    def fake_run_model(model, doc_ids, *, on_unit, **_):
        outcomes = {d: runner.Outcome(**o) for d, o in selfcheck.selfcheck_outcomes().items()}  # fmt: skip
        for d in doc_ids:
            on_unit(d, {"record": key(d)}, outcomes[d], 1.0)
        return selfcheck.selfcheck_run(), outcomes

    llm._client.digests.update({MODEL: "sha256:q", llm.FALLBACK_MODEL: "sha256:g"})
    monkeypatch.setattr(runner, "EvalDatabase", NoDatabase)
    monkeypatch.setattr(runner, "run_model", fake_run_model)
    monkeypatch.setattr(runner, "DATASET_DIR", tmp_path / "dataset")
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(history, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")
    return tmp_path


def test_a_live_run_keeps_its_report_next_to_its_history_entry(no_model_run):
    assert runner.main(["--live", "--model", MODEL, "--label", "baseline"]) == 0
    (entry_path,) = (no_model_run / "history").glob("*.json")
    entry = json.loads(entry_path.read_text(encoding="utf-8"))
    report_dir = no_model_run / entry["report"]
    assert entry["report"] == f"reports/{entry_path.stem}"
    assert entry_path.stem.endswith("-baseline")
    assert {p.name for p in report_dir.iterdir()} == {"report.json", "report.md"}
    assert not (no_model_run / "results").exists()


def test_a_run_that_is_not_kept_writes_to_the_ignored_results(no_model_run):
    assert (
        runner.main(["--live", "--no-history", "--model", MODEL, "--label", "try"]) == 0
    )
    assert (no_model_run / "results" / "try" / "report.md").exists()
    assert not (no_model_run / "reports").exists()
    assert not (no_model_run / "history").exists()


def test_a_report_written_elsewhere_keeps_no_machine_path(
    no_model_run, tmp_path_factory
):
    out = tmp_path_factory.mktemp("elsewhere")
    assert runner.main(["--live", "--model", MODEL, "--out", str(out)]) == 0
    (entry_path,) = (no_model_run / "history").glob("*.json")
    assert json.loads(entry_path.read_text(encoding="utf-8"))["report"] is None
    assert (out / "report.json").exists()


def test_the_held_out_split_can_be_chosen(monkeypatch):
    class Chosen(Exception):
        pass

    def select(docs, split):
        raise Chosen(split)

    monkeypatch.setattr(runner, "select", select)
    with pytest.raises(Chosen, match="held_out"):
        runner.main(["--replay", "--split", "held_out"])


# -------------------------------------------------------------------
# Checkpoints and resume (evals/progress.py)
# -------------------------------------------------------------------
class Killed(BaseException):
    """Stands in for the process being killed mid-document."""


@pytest.fixture
def eval_db(db, monkeypatch):
    class TestDatabase:
        user_id = add_account(db)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(runner, "EvalDatabase", TestDatabase)


def live_args(tmp_path, label, *more):
    return ["--live", "--model", MODEL, "--docs", "d09,d02",
            "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / label),
            "--no-history", *more]  # fmt: skip


def comparable(path) -> dict:
    """A report without what differs between two runs of the same units."""
    report = json.loads((path / "report.json").read_text(encoding="utf-8"))
    report.pop("generated_at")
    report.pop("label")
    for m in report["models"].values():
        m.pop("seconds_per_document")
        for d in m["documents"]:
            d.pop("seconds")
    return report


def both_documents():
    return replies_for("d09", "lab_report") + replies_for("d02", "prescription")


@pytest.mark.db
def test_a_killed_run_resumes_to_the_report_of_an_uninterrupted_one(
    eval_db, model_client, tmp_path, capsys
):
    from evals import progress

    model_client.digests[MODEL] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    model_client.replies[MODEL] = both_documents()
    assert runner.main(live_args(tmp_path, "whole", "--label", "whole")) == 0
    whole = comparable(tmp_path / "whole")
    assert not (progress.RESULTS_DIR / "whole").exists()  # removed once reported

    # Killed during the second document: the first is kept, the second not.
    # A cold pass (--fresh), so it calls the model as the first run did.
    model_client.replies[MODEL] = replies_for("d09", "lab_report") + [Killed()]
    with pytest.raises(Killed):
        runner.main(live_args(tmp_path, "cut", "--label", "cut", "--fresh"))
    units = progress.RESULTS_DIR / "cut" / "progress" / "units"
    (kept,) = units.iterdir()
    assert kept.name.startswith(f"{MODEL.replace(':', '_')}_d09-")
    out = capsys.readouterr().out
    assert "d09: " in out and "1 units left" in out

    # A new start under the same name is refused; --resume carries on.
    model_client.replies[MODEL] = replies_for("d02", "prescription")
    assert runner.main(live_args(tmp_path, "cut", "--label", "cut", "--fresh")) == 2
    assert "already has progress" in capsys.readouterr().err
    calls = len(model_client.calls)
    assert runner.main(live_args(tmp_path, "cut", "--resume", "cut", "--fresh")) == 0
    assert len(model_client.calls) - calls == len(replies_for("d02", "prescription"))
    assert "resuming cut: 1 of 2 units done" in capsys.readouterr().out
    cut = comparable(tmp_path / "cut")
    assert cut.pop("fresh") and not whole.pop("fresh")
    assert cut == whole


@pytest.mark.db
def test_a_resume_is_refused_when_it_would_change_cold_to_incremental(
    eval_db, model_client, tmp_path, capsys
):
    model_client.digests.update({MODEL: "sha256:abc", llm.FALLBACK_MODEL: "sha256:d"})
    model_client.replies[MODEL] = replies_for("d09", "lab_report") + [Killed()]
    with pytest.raises(Killed):
        runner.main(live_args(tmp_path, "k", "--label", "k", "--fresh"))
    assert runner.main(live_args(tmp_path, "k", "--resume", "k")) == 2
    assert "can't be resumed" in capsys.readouterr().err


@pytest.mark.db
def test_a_resume_is_refused_when_a_prompt_or_option_changed(
    eval_db, model_client, tmp_path, monkeypatch, capsys
):
    from evals import history

    model_client.digests.update({MODEL: "sha256:abc", llm.FALLBACK_MODEL: "sha256:d"})
    model_client.replies[MODEL] = replies_for("d09", "lab_report") + [Killed()]
    with pytest.raises(Killed):
        runner.main(live_args(tmp_path, "r", "--label", "r"))
    hashes = history.prompt_hashes()
    changed = {**hashes, "extract_page": "0" * 64}
    monkeypatch.setattr(history, "prompt_hashes", lambda: changed)
    assert runner.main(live_args(tmp_path, "r", "--resume", "r")) == 2
    err = capsys.readouterr().err
    assert "can't be resumed" in err and "the prompts (extract_page)" in err
    monkeypatch.setattr(history, "prompt_hashes", lambda: hashes)
    monkeypatch.setitem(llm.GENERATION_OPTIONS, "seed", 1)
    assert runner.main(live_args(tmp_path, "r", "--resume", "r")) == 2
    assert "the generation options" in capsys.readouterr().err
    assert model_client.calls[-1]["options"]["seed"] == 0  # nothing more was run


@pytest.mark.db
def test_an_outage_of_both_models_stops_the_run_and_keeps_no_unit(
    eval_db, model_client, tmp_path, capsys
):
    from evals import progress

    model_client.digests.update({MODEL: "sha256:abc", llm.FALLBACK_MODEL: "sha256:d"})
    model_client.replies[MODEL] = [ConnectionError("refused")]
    model_client.replies[llm.FALLBACK_MODEL] = [ConnectionError("refused")]
    assert runner.main(live_args(tmp_path, "down", "--label", "down")) == 3
    err = capsys.readouterr().err
    assert "STOPPED" in err and "--resume down" in err
    progress_dir = progress.RESULTS_DIR / "down" / "progress"
    assert (progress_dir / "run.json").exists()
    assert not (progress_dir / "units").exists()
    assert not runner.cassette_path(MODEL, "d09", tmp_path / "c").exists()
    assert not (tmp_path / "down").exists()  # no report


def test_a_live_run_needs_the_installed_digests(model_client, capsys):
    assert runner.main(["--live", "--model", MODEL, "--docs", "d09"]) == 2
    assert "no installed digest" in capsys.readouterr().err


# -------------------------------------------------------------------
# Replay checks the model build
# -------------------------------------------------------------------
@pytest.fixture
def history_dir(tmp_path, monkeypatch):
    from evals import history

    monkeypatch.setattr(history, "HISTORY_DIR", tmp_path / "history")

    def write(digests, mode="live"):
        history.write_entry({"label": f"l-{len(digests)}-{mode}", "mode": mode,
                             "generated_at": "2026-11-21T10:00:00+00:00",
                             "digests": digests, "models": {}}, history.HISTORY_DIR)  # fmt: skip

    return write


def test_replay_expects_the_build_of_the_latest_live_run(history_dir):
    history_dir({MODEL: "sha256:live"})
    history_dir({MODEL: "sha256:a-replay"}, mode="replay")  # not a recording
    assert runner.replay_digests([MODEL], {MODEL: None}) == {MODEL: "sha256:live"}
    assert runner.replay_digests([MODEL], {MODEL: "sha256:live"}) == {
        MODEL: "sha256:live"
    }


def test_replay_is_refused_when_the_installed_build_differs(history_dir, capsys):
    history_dir({MODEL: "sha256:live"})
    assert runner.replay_digests([MODEL], {MODEL: "sha256:pulled-again"}) is None
    assert "re-record" in capsys.readouterr().err


def test_without_history_the_installed_build_is_expected(history_dir):
    assert runner.replay_digests([MODEL], {MODEL: "sha256:mine"}) == {
        MODEL: "sha256:mine"
    }
    assert runner.replay_digests([MODEL], {MODEL: None}) == {}


@pytest.mark.db
def test_a_replay_of_cassettes_from_another_build_fails(
    recorded, history_dir, tmp_path, monkeypatch, capsys
):
    cassette, user, *_ = recorded

    class TestDatabase(NoDatabase):
        user_id = user

    monkeypatch.setattr(runner, "EvalDatabase", TestDatabase)
    for e in cassette.entries:
        e.digest = "sha256:old-build"
    cassette.save(runner.cassette_path(MODEL, "d09", tmp_path / "c"))
    history_dir({MODEL: "sha256:new-build"})
    code = runner.main(["--replay", "--model", MODEL, "--docs", "d09",
                        "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / "o")])  # fmt: skip
    assert code == 2
    assert "recorded with digest sha256:old-build" in capsys.readouterr().err


# -------------------------------------------------------------------
# Stages
# -------------------------------------------------------------------
def page_replies(doc_id: str) -> list[str]:
    return ["\n".join(p.lines) for p in key(doc_id).pages]


def test_a_vision_run_reads_the_pages_and_makes_no_record(db, model_client):
    model_client.replies[MODEL] = page_replies("d09")
    cassette = Cassette()
    run, outcomes = runner.run_model(
        MODEL, ["d09"], user_id=add_account(db), stage="vision",
        client_for=lambda doc: RecordingClient(model_client, cassette),
    )  # fmt: skip
    (result,) = run.documents
    assert result.record is None
    assert result.transcription.values.value == 1.0
    assert outcomes["d09"] == runner.Outcome(None, [], None)
    assert len(cassette.entries) == len(key("d09").pages)  # no classify, no parse


def test_a_reasoning_run_parses_the_expected_transcription(db, model_client):
    model_client.replies[MODEL] = replies_for("d09", "lab_report")[-2:]
    cassette = Cassette()
    run, outcomes = runner.run_model(
        MODEL, ["d09"], user_id=add_account(db), stage="reasoning",
        client_for=lambda doc: RecordingClient(model_client, cassette),
    )  # fmt: skip
    (result,) = run.documents
    assert result.transcription is None
    assert result.record.all_fields.f1 == 1.0
    assert outcomes["d09"] == runner.Outcome(
        "checks_passed", [], "primary", route=ROUTED_BY_RULE
    )
    # Classify and parse; no page was read.
    assert len(cassette.entries) == 2
    assert not any(m.get("images") for c in model_client.calls for m in c["messages"])


def test_each_stage_keeps_its_own_cassettes(tmp_path):
    assert runner.cassette_path(MODEL, "d01", tmp_path, "vision") == (
        tmp_path / "vision" / "qwen3.5_4b" / "d01.json"
    )
    assert runner.cassette_path(MODEL, "d01", tmp_path, "e2e") == (
        runner.cassette_path(MODEL, "d01", tmp_path)
    )


def stage_args(tmp_path, stage, label, mode="--live"):
    return [mode, "--stage", stage, "--model", MODEL, "--docs", "d09",
            "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / label),
            "--no-history", "--label", label]  # fmt: skip


@pytest.mark.db
def test_a_live_e2e_run_reads_its_pages_from_the_vision_cassettes(
    eval_db, model_client, tmp_path, history_dir
):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    model_client.replies[MODEL] = [
        (page, "stop", {"total_duration": 9e9}) for page in page_replies("d09")
    ]
    assert runner.main(stage_args(tmp_path, "vision", "v")) == 0
    vision = json.loads((tmp_path / "v" / "report.json").read_text(encoding="utf-8"))
    assert vision["stage"] == "vision"
    assert vision["value_recall_gate"] == {MODEL: True}
    assert vision["models"][MODEL]["documents"][0]["record"] is None

    model_client.replies[MODEL] = replies_for("d09", "lab_report")[-2:]
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "e")) == 0
    assert len(model_client.calls) - calls == 2  # classify and parse only
    e2e = json.loads((tmp_path / "e" / "report.json").read_text(encoding="utf-8"))
    (doc,) = e2e["models"][MODEL]["documents"]
    assert doc["record"]["all_fields"]["f1"] == 1.0
    assert doc["transcription"]["values"]["value"] == 1.0
    assert doc["seconds"] >= 9  # the reused reading's model time counts

    # The e2e cassette holds the reused reading too, so it replays alone.
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "r", "--replay")) == 0
    assert len(model_client.calls) == calls


@pytest.mark.db
def test_after_both_stages_an_e2e_run_calls_the_model_only_where_it_differs(
    eval_db, model_client, tmp_path, history_dir
):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    model_client.replies[MODEL] = page_replies("d09")
    assert runner.main(stage_args(tmp_path, "vision", "v")) == 0
    model_client.replies[MODEL] = replies_for("d09", "lab_report")[-2:]
    assert runner.main(stage_args(tmp_path, "reasoning", "r")) == 0

    # The page was read exactly as expected, so classify and parse are the
    # reasoning run's requests: nothing is left to ask the model.
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "e")) == 0
    assert len(model_client.calls) == calls
    e2e = json.loads((tmp_path / "e" / "report.json").read_text(encoding="utf-8"))
    (doc,) = e2e["models"][MODEL]["documents"]
    assert doc["record"]["all_fields"]["f1"] == 1.0


# -------------------------------------------------------------------
# Tiers (docs/adr/0009-measured-evals.md)
# -------------------------------------------------------------------
def tier_args(argv):
    """The arguments main() would run with, after --tier's defaults."""
    import argparse

    args = argparse.Namespace(tier=None, docs=None, models=None, stage=None,
                              no_history=False)  # fmt: skip
    for flag, value in argv.items():
        setattr(args, flag, value)
    runner.apply_tier(args)
    return args


def test_the_tiers_come_from_the_manifest():
    every = list(runner.documents())
    assert runner.tier_documents("quick") == ["d02", "d09"]
    assert runner.tier_documents("heavy") == ["d25"]
    assert runner.tier_documents("regression") == [d for d in every if d != "d25"]
    assert runner.tier_documents("milestone") == every


def test_a_tier_runs_the_primary_end_to_end_on_its_documents():
    args = tier_args({"tier": "regression"})
    assert args.models == [llm.PRIMARY_MODEL] and args.stage == "e2e"
    assert "d25" not in args.docs.split(",") and len(args.docs.split(",")) == 24
    assert not args.no_history


def test_flags_given_win_over_the_tier():
    args = tier_args({"tier": "heavy", "docs": "d01", "models": ["m"],
                      "stage": "vision"})  # fmt: skip
    assert (args.docs, args.models, args.stage) == ("d01", ["m"], "vision")


def test_the_quick_tier_adds_the_named_documents_and_keeps_no_history():
    args = tier_args({"tier": "quick", "docs": "d05,d09"})
    assert args.docs == "d02,d09,d05"
    assert args.no_history


def test_without_a_tier_nothing_changes_but_the_default_stage():
    args = tier_args({"docs": "d05"})
    assert (args.docs, args.models, args.stage) == ("d05", None, "e2e")


def test_a_quick_live_run_writes_to_the_ignored_results_only(no_model_run):
    assert runner.main(["--live", "--tier", "quick", "--label", "q"]) == 0
    report = json.loads(
        (no_model_run / "results" / "q" / "report.json").read_text(encoding="utf-8")
    )
    assert report["tier"] == "quick"
    assert sorted(report["models"]) == [MODEL]
    assert [d["document_id"] for d in report["models"][MODEL]["documents"]] == [
        "d02", "d09"
    ]  # fmt: skip
    assert not (no_model_run / "history").exists()


def test_a_regression_run_names_its_tier_in_its_history_entry(no_model_run):
    assert runner.main(["--live", "--tier", "regression"]) == 0
    (entry_path,) = (no_model_run / "history").glob("*.json")
    assert entry_path.stem.endswith("-live-regression")
    entry = json.loads(entry_path.read_text(encoding="utf-8"))
    assert entry["tier"] == "regression"
    assert "d25" not in entry["documents"][MODEL]


# -------------------------------------------------------------------
# Incremental live runs (docs/adr/0009-measured-evals.md)
# -------------------------------------------------------------------
def report_of(tmp_path, label) -> dict:
    return json.loads((tmp_path / label / "report.json").read_text(encoding="utf-8"))


def calls_of(report) -> dict:
    return report["models"][MODEL]["calls"]


@pytest.fixture
def digests(model_client):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    return model_client


@pytest.mark.db
def test_a_second_live_run_answers_every_unchanged_request_from_the_first(
    eval_db, digests, tmp_path, history_dir
):
    model_client = digests
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    assert runner.main(stage_args(tmp_path, "e2e", "one")) == 0
    first = report_of(tmp_path, "one")
    assert calls_of(first) == {"live": 3, "reused": 0}
    path = runner.cassette_path(MODEL, "d09", tmp_path / "c")
    recorded = path.read_bytes()

    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "two")) == 0
    assert len(model_client.calls) == calls  # nothing changed: no model call
    second = report_of(tmp_path, "two")
    assert calls_of(second) == {"live": 0, "reused": 3}
    assert second["models"][MODEL]["documents"][0]["calls"] == calls_of(second)
    assert second["models"][MODEL]["summary"] == first["models"][MODEL]["summary"]
    assert path.read_bytes() == recorded  # the new cassette holds every reply
    assert "0 live, 3 reused" in (tmp_path / "two" / "report.md").read_text("utf-8")


@pytest.mark.db
def test_after_a_prompt_change_only_the_changed_requests_reach_the_model(
    eval_db, digests, tmp_path, history_dir, monkeypatch
):
    model_client = digests
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    assert runner.main(stage_args(tmp_path, "e2e", "one")) == 0

    real = nodes.prompt
    monkeypatch.setattr(
        nodes, "prompt", lambda name: real(name) + ("\nNew rule." if name == "parse_lab_report" else "")
    )  # fmt: skip
    model_client.replies[MODEL] = replies_for("d09", "lab_report")[-1:]
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "two")) == 0
    assert len(model_client.calls) - calls == 1  # the parse alone
    assert calls_of(report_of(tmp_path, "two")) == {"live": 1, "reused": 2}

    # The new cassette replays on its own, under the changed prompt.
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "r", "--replay")) == 0
    assert len(model_client.calls) == calls


@pytest.mark.db
def test_a_fresh_run_reuses_nothing(eval_db, digests, tmp_path, history_dir):
    model_client = digests
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    assert runner.main(stage_args(tmp_path, "e2e", "one")) == 0
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    calls = len(model_client.calls)
    assert runner.main([*stage_args(tmp_path, "e2e", "cold"), "--fresh"]) == 0
    assert len(model_client.calls) - calls == 3
    cold = report_of(tmp_path, "cold")
    assert calls_of(cold) == {"live": 3, "reused": 0}
    assert cold["fresh"] is True
    assert "a cold pass" in (tmp_path / "cold" / "report.md").read_text("utf-8")


@pytest.mark.db
def test_a_reply_recorded_with_another_model_build_is_not_reused(
    eval_db, digests, tmp_path, history_dir
):
    model_client = digests
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    assert runner.main(stage_args(tmp_path, "e2e", "one")) == 0
    model_client.digests[MODEL] = "sha256:newer"
    model_client.replies[MODEL] = replies_for("d09", "lab_report")
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "e2e", "two")) == 0
    assert len(model_client.calls) - calls == 3
    assert calls_of(report_of(tmp_path, "two")) == {"live": 3, "reused": 0}


@pytest.mark.db
def test_a_stage_run_reuses_its_own_previous_recording(
    eval_db, digests, tmp_path, history_dir
):
    model_client = digests
    model_client.replies[MODEL] = page_replies("d09")
    assert runner.main(stage_args(tmp_path, "vision", "one")) == 0
    calls = len(model_client.calls)
    assert runner.main(stage_args(tmp_path, "vision", "two")) == 0
    assert len(model_client.calls) == calls
    assert calls_of(report_of(tmp_path, "two")) == {"live": 0, "reused": 1}


def entry_for(request: str, reply: str):
    from evals.cassettes import Entry

    return Entry(model=MODEL, digest="sha256:abc", request=request, prompt="p",
                 input="i", options="o", reply=reply, done_reason="stop")  # fmt: skip


def test_the_own_recording_answers_before_the_stages_and_only_once(tmp_path):
    root = tmp_path / "c"
    Cassette([entry_for("page", "own page"), entry_for("parse", "own parse")]).save(
        runner.cassette_path(MODEL, "d09", root)
    )
    Cassette([entry_for("page", "vision page"), entry_for("other", "v")]).save(
        runner.cassette_path(MODEL, "d09", root, "vision")
    )
    merged = runner.earlier_cassette(MODEL, "d09", root)
    assert [(e.request, e.reply) for e in merged.entries] == [
        ("page", "own page"), ("parse", "own parse"), ("other", "v")
    ]  # fmt: skip
    # A stage other than e2e reuses its own recording alone.
    vision = runner.earlier_cassette(MODEL, "d09", root, "vision")
    assert [e.reply for e in vision.entries] == ["vision page", "v"]
    assert runner.earlier_cassette(MODEL, "d09", root, "reasoning") is None


def test_a_live_milestone_run_is_cold_and_a_replay_of_it_is_not_refused():
    live = tier_args({"tier": "milestone", "live": True, "fresh": False})
    assert live.fresh and live.docs.split(",") == list(runner.documents())
    replay = tier_args({"tier": "milestone", "live": False, "fresh": False})
    assert not replay.fresh


def test_fresh_is_only_for_a_live_run(capsys):
    with pytest.raises(SystemExit):
        runner.main(["--replay", "--fresh"])
    assert "--fresh is for a --live run" in capsys.readouterr().err


def test_a_history_entry_says_whether_it_was_cold_and_counts_the_calls(
    no_model_run,
):
    assert runner.main(["--live", "--tier", "milestone", "--label", "m"]) == 0
    (entry_path,) = (no_model_run / "history").glob("*.json")
    entry = json.loads(entry_path.read_text(encoding="utf-8"))
    assert entry["fresh"] is True and entry["tier"] == "milestone"
    assert set(entry["calls"]) == {MODEL}
