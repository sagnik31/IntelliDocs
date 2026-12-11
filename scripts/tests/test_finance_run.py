"""
The finance pack's end-to-end eval (evals/finance_run.py): synthetic
invoices through the real graph from the worker's first state, with a
recording client over the fake model, then replayed from the cassettes,
scored against the keys, and resumed after a kill.
"""

import json

import pytest

import llm
from db_rows import add_account
from evals import finance_run, progress
from evals import run as runner
from evals.finance_faultcheck import answer_key, parse_of

MODEL = llm.PRIMARY_MODEL


def replies_for(doc_id: str) -> list[str]:
    key = answer_key(doc_id)
    return [
        *("\n".join(p.lines) for p in key.pages),
        json.dumps({"document_type": key.document.type.value}),
        parse_of(key).model_dump_json(),
    ]


class Killed(BaseException):
    """Stands in for the process being killed mid-document."""


@pytest.fixture
def eval_db(db, database_url, monkeypatch):
    class TestDatabase:
        user_id = add_account(db)
        url = database_url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(runner, "EvalDatabase", TestDatabase)


@pytest.fixture(autouse=True)
def own_history(tmp_path, monkeypatch):
    """A replay checks digests against the pack's history: use an empty one,
    not the committed live runs, whose digests aren't the fake model's."""
    monkeypatch.setattr(finance_run, "HISTORY_DIR", tmp_path / "history")


@pytest.fixture
def digests(model_client):
    model_client.digests[MODEL] = "sha256:abc"
    model_client.digests[llm.FALLBACK_MODEL] = "sha256:def"
    return model_client


def args(tmp_path, label, *more, mode="--live", docs="i11,i12,i13"):
    return [mode, "--model", MODEL, "--docs", docs,
            "--cassettes", str(tmp_path / "c"), "--out", str(tmp_path / label),
            "--label", label, "--no-history", *more]  # fmt: skip


def report_of(path) -> dict:
    report = json.loads((path / "report.json").read_text(encoding="utf-8"))
    for key in ("generated_at", "label", "fresh"):
        report.pop(key, None)
    for m in report["models"].values():
        for k in ("seconds_per_document", "seconds_total", "calls"):
            m.pop(k)
        for d in m["documents"]:
            d.pop("seconds")
            d.pop("calls")
    return report


def documents(report: dict) -> dict:
    return {d["id"]: d for d in report["models"][MODEL]["documents"]}


@pytest.mark.db
def test_a_live_run_reads_each_folder_in_order_and_scores_it(
    eval_db, digests, tmp_path
):
    digests.replies[MODEL] = (
        replies_for("i11") + replies_for("i12") + replies_for("i13")
    )

    assert finance_run.main(args(tmp_path, "live")) == 0

    report = json.loads((tmp_path / "live" / "report.json").read_text("utf-8"))
    assert report["pack"] == "finance"
    docs = documents(report)
    # Read the keys back: every value right, each routed where expected.
    for doc_id in ("i11", "i12", "i13"):
        rec = docs[doc_id]["record"]
        assert rec["type_correct"] and rec["fields_correct"] == rec["fields_expected"]
        assert docs[doc_id]["end_state"] == docs[doc_id]["expected_end_state"]
    assert docs["i11"]["signals"] == ["LC-46"]
    # i12 was read before its twin, which the duplicate check then finds.
    assert docs["i12"]["end_state"] == "checks_passed"
    assert docs["i13"]["signals"] == ["LC-48"]
    s = report["models"][MODEL]["summary"]
    assert s["routing"]["hits"] == s["routing"]["total"] == 3
    assert s["expected_signals_raised"] == {"hits": 2, "total": 2, "rate": 1.0}
    assert s["clean_flagged"] == 0
    # One cassette per document, which a replay answers from alone.
    assert sorted(p.name for p in (tmp_path / "c").rglob("*.json")) == [
        "i11.json", "i12.json", "i13.json"
    ]  # fmt: skip
    calls = len(digests.calls)
    assert finance_run.main(args(tmp_path, "again", mode="--replay")) == 0
    assert len(digests.calls) == calls
    assert report_of(tmp_path / "again") == report_of(tmp_path / "live")


@pytest.mark.db
def test_a_killed_run_resumes_to_the_report_of_an_uninterrupted_one(
    eval_db, digests, tmp_path, capsys
):
    digests.replies[MODEL] = replies_for("i12") + replies_for("i13")
    assert finance_run.main(args(tmp_path, "whole", docs="i12,i13")) == 0
    whole = report_of(tmp_path / "whole")

    digests.replies[MODEL] = replies_for("i12") + [Killed()]
    with pytest.raises(Killed):
        finance_run.main(args(tmp_path, "cut", "--fresh", docs="i12,i13"))
    assert (progress.RESULTS_DIR / "cut" / "progress").exists()

    # The finished i12 is stored again before i13 is read, so its duplicate
    # check sees it as the uninterrupted run's did.
    digests.replies[MODEL] = replies_for("i13")
    resume = args(tmp_path, "cut", "--fresh", docs="i12,i13")
    resume[resume.index("--label")] = "--resume"
    assert finance_run.main(resume) == 0
    assert "resuming cut: 1 of 2 units done" in capsys.readouterr().out
    assert report_of(tmp_path / "cut") == whole
    assert documents(whole)["i13"]["signals"] == ["LC-48"]


def test_a_replay_with_no_cassettes_says_so_and_passes(tmp_path, capsys):
    assert finance_run.main(["--replay", "--cassettes", str(tmp_path / "none")]) == 0
    assert "no cassettes yet" in capsys.readouterr().out


def test_the_other_evals_cassettes_are_not_the_end_to_end_ones(tmp_path, capsys):
    # The injection, repair and chat evals record under the same root.
    for rel in ("injection/m/i01-instruction.json", "repair/fixed/m/i04-x-1.json",
                "chat/m/sharma-count.json"):  # fmt: skip
        (tmp_path / "c" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "c" / rel).write_text("{}", encoding="utf-8")
    assert finance_run.main(["--replay", "--cassettes", str(tmp_path / "c")]) == 0
    assert "no cassettes yet" in capsys.readouterr().out


def test_the_runner_dispatches_the_finance_pack(tmp_path, capsys):
    argv = ["--pack", "finance", "--replay", "--cassettes", str(tmp_path / "none")]
    assert runner.main(argv) == 0
    assert "finance: no cassettes yet" in capsys.readouterr().out


def test_a_replay_with_a_missing_cassette_fails_with_re_record(
    tmp_path, digests, monkeypatch, capsys
):
    class NoDatabase:
        user_id, url = "u", "postgresql://x/none"

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(runner, "EvalDatabase", NoDatabase)
    other = tmp_path / "c" / "m" / "i02.json"  # another document's
    other.parent.mkdir(parents=True)
    other.write_text("{}", encoding="utf-8")

    assert finance_run.main(args(tmp_path, "r", mode="--replay", docs="i01")) == 2
    assert "re-record" in capsys.readouterr().err


def test_documents_are_selected_in_id_order_and_unknown_ones_refused():
    assert finance_run.select("i13,i12", None) == ["i12", "i13"]
    assert finance_run.select(None, "dev") == ["i01", "i02", "i03"]
    with pytest.raises(SystemExit):
        finance_run.select("i99", None)
