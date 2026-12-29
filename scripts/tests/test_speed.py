"""
evals/speed.py: the models' time and tokens, read from the recordings and the
live reports. Built here from made-up calls, then run on the committed ones.
"""

import json
import re

import pytest

from evals import speed
from evals.cassettes import Cassette, Entry
from evals.stats import spread

PRIMARY, FALLBACK = "qwen3.5:4b", "gemma4:e2b"


def call(seconds=10.0, tokens=(100, 20), model=PRIMARY, **left_out) -> Entry:
    """A recorded call: four fifths of its time reading, one fifth writing."""
    done = {
        "prompt_eval_count": tokens[0],
        "eval_count": tokens[1],
        "total_duration": round(seconds * 1e9),
        "prompt_eval_duration": round(seconds * 0.8e9),
        "eval_duration": round(seconds * 0.2e9),
    } | left_out
    return Entry(model, "d", "r", "p", "i", "o", "text", "stop", done)


def live_run(root, documents, name="2026-01-01-e2e", history=True):
    """A report as evals.run keeps one; a replay's has no history entry."""
    folder = root / "reports" / name
    folder.mkdir(parents=True)
    report = {"models": {PRIMARY: {"documents": documents}}}
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    if history:
        (root / "history").mkdir()
        (root / "history" / f"{name}.json").write_text("{}", encoding="utf-8")
    return folder


# -------------------------------------------------------------------
# Time and tokens per question or document
# -------------------------------------------------------------------
def test_a_question_takes_the_time_and_tokens_of_all_its_calls():
    found = speed.of_calls([[call(10), call(20, (200, 30))], [call(50)]])

    assert found["seconds"]["median"] == 40.0  # 30 and 50
    assert found["input_tokens"]["median"] == 200  # 300 and 100
    assert found["output_tokens"]["median"] == 35  # 50 and 20
    assert (found["reading"], found["writing"]) == pytest.approx((0.8, 0.2))


def test_a_question_settled_by_code_is_counted_apart_and_never_as_no_time():
    found = speed.of_calls([[], [call(30)]])

    assert (found["units"], found["asked"]) == (2, 1)
    assert found["seconds"] == {
        "median": 30.0,
        "p90": 30.0,
        "counted": 1,
        "missing": 0,
    }


@pytest.mark.parametrize("held", [0, None])
def test_a_call_with_no_time_leaves_its_whole_question_out(held):
    """Half a question's time would make it look fast."""
    units = [[call(10), call(total_duration=held)], [call(40)]]

    found = speed.of_calls(units)

    assert found["seconds"]["median"] == 40.0
    assert (found["seconds"]["counted"], found["seconds"]["missing"]) == (1, 1)
    assert "1 with none recorded" in "\n".join(speed.chat_lines("x", units, "then"))


def test_a_failed_call_has_no_figures_and_is_missing_too():
    failed = Entry(PRIMARY, "d", "r", "p", "i", "o", "", None, error={"type": "x"})

    found = speed.of_calls([[call(10), failed]])

    for name in ("seconds", "input_tokens", "output_tokens"):
        assert (found[name]["counted"], found[name]["missing"]) == (0, 1)


def test_no_time_at_all_is_said_and_not_printed_as_a_number():
    text = "\n".join(speed.chat_lines("x", [[call(total_duration=0)]], "then"))

    assert "s of model time not recorded" in text
    assert "reading and writing times not recorded" in text


def test_a_spread_leaves_out_what_was_not_recorded():
    assert spread([None, 0, 4, 2]) == {
        "median": 3.0,
        "p90": 4,
        "counted": 2,
        "missing": 2,
    }


# -------------------------------------------------------------------
# A live report's times
# -------------------------------------------------------------------
def test_documents_an_hour_come_from_the_total_time(tmp_path):
    """One slow document lowers it, as it holds up the queue."""
    folder = live_run(tmp_path, [{"seconds": s} for s in (600, 600, 2400)])

    found = speed.of_report(folder)[PRIMARY]

    assert found["seconds"]["median"] == 600
    assert found["an_hour"] == 3.0


def test_a_document_with_no_time_is_missing_and_not_done_in_none(tmp_path):
    folder = live_run(tmp_path, [{"seconds": 1800}, {"seconds": 0}, {}])

    found = speed.of_report(folder)[PRIMARY]

    assert (found["seconds"]["counted"], found["seconds"]["missing"]) == (1, 2)
    assert found["an_hour"] == 2.0


def test_a_replays_report_is_refused(tmp_path):
    folder = live_run(tmp_path, [{"seconds": 1.0}], "2026-01-02-replay", history=False)

    with pytest.raises(ValueError, match="not a live run"):
        speed.of_report(folder)


def test_the_committed_replay_reports_are_refused():
    replays = [p for p in (speed.EVALS / "reports").glob("*-replay-*") if p.is_dir()]

    assert replays
    for folder in replays:
        with pytest.raises(ValueError, match="not a live run"):
            speed.of_report(folder)


def test_the_calls_the_fallback_answered_are_counted():
    units = [[call(), call(model=FALLBACK)], [call()]]
    source = speed.Documents("c", "reports/r", "then", "then")
    timed = {"seconds": spread([60, 60]), "an_hour": 60.0}

    text = "\n".join(speed.document_lines("x", PRIMARY, timed, units, source))

    assert "3, 1 of them by the fallback" in text


def test_a_folder_with_no_recordings_fails_rather_than_reporting_nothing(tmp_path):
    with pytest.raises(ValueError, match="no recordings"):
        speed.units_in(tmp_path)


def test_recordings_are_read_a_unit_a_file(tmp_path):
    Cassette([call(), call()]).save(tmp_path / "a.json")
    Cassette([]).save(tmp_path / "b.json")

    assert [len(u) for u in speed.units_in(tmp_path)] == [2, 0]


# -------------------------------------------------------------------
# The committed recordings and reports
# -------------------------------------------------------------------
def test_every_committed_question_and_document_has_its_time_and_tokens():
    folders = [speed.EVALS / c.cassettes for c in speed.CHATS.values()]
    for source in speed.DOCUMENTS.values():
        for model, timed in speed.of_report(speed.EVALS / source.report).items():
            assert timed["seconds"]["missing"] == 0
            folders.append(speed.EVALS / source.cassettes / model.replace(":", "_"))
    for folder in folders:
        found = speed.of_calls(speed.units_in(folder))
        for name in ("seconds", "input_tokens", "output_tokens"):
            assert found[name]["counted"] == found["asked"] > 0, (folder, name)
            assert found[name]["missing"] == 0, (folder, name)


def test_the_dates_printed_are_the_newest_runs():
    """A new recording brings a new section to the chat page, and must bring
    its date here."""
    page = (speed.EVALS.parents[1] / "docs/evals/chat.md").read_text(encoding="utf-8")
    titles = {
        "patients": "Chat, patients",
        "invoices": "Finance chat",
        "mixed": "Chat over several patients and vendors",
    }
    for name, title in titles.items():
        runs = re.findall(rf"^## {title}.*\((\d{{4}}-\d\d-\d\d)\)", page, re.M)
        assert runs, title
        assert speed.CHATS[name].recorded.endswith(max(runs)), title


def test_the_report_labels_every_time_with_the_machine_and_a_date():
    text = "\n".join(speed.lines())

    assert speed.MACHINE in text.splitlines()[0]
    assert text.count("; recorded 2026-") == 4
    assert text.count("  timed       2026-") == 4
    assert text.count("  recorded    2026-") == 4
