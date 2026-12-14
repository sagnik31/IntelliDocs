"""The replay gate measures work done, even for deterministic zero-call units."""

import json
from pathlib import Path
import anyio
import pytest
from evals import verify_recordings as verify
from evals.cassettes import (
    Cassette,
    ReplayClient,
    Entry,
    replay_observer,
    CassetteMiss,
    request_key,
)
from evals.mcp_replay import Tools


def test_reviewed_inventory():
    files = verify.inventory()
    assert len(files) >= 611
    assert sum(verify.suite(p) == "medical-repair" for p in files) >= 126
    assert sum(verify.suite(p) == "finance-repair" for p in files) >= 60
    verify.check_exclusions()


def test_deleted_file_and_missing_report_fail(tmp_path):
    (tmp_path / "recordings.txt").write_text("1 cassettes/model/file.json")
    with pytest.raises(ValueError, match="missing="):
        verify.inventory(tmp_path)
    with pytest.raises(ValueError, match="missing report"):
        verify.require_report(tmp_path)


@pytest.mark.parametrize("pack", ["", "finance"])
def test_no_pack_can_exclude_a_recording(tmp_path, pack):
    (tmp_path / "stale_recordings.json").write_text("{}")
    (tmp_path / pack).mkdir(exist_ok=True)
    (tmp_path / pack / "stale_recordings.json").write_text(
        json.dumps({"e2e": {"model": ["unit"]}})
    )
    with pytest.raises(ValueError, match="stale exclusions"):
        verify.check_exclusions(tmp_path)


def test_changed_tool_call_and_extra_call_fail():
    with pytest.raises(ValueError, match="tool call mismatch"):
        anyio.run(
            Tools([{"name": "lookup", "arguments": {"x": 1}}]).call_tool,
            "lookup",
            {"x": True},
        )
    with pytest.raises(ValueError, match="extra tool call"):
        anyio.run(Tools([]).call_tool, "lookup", {})


PATH = Path("cassettes/chat/model/question.json")


def test_no_completion_for_a_skipped_zero_call_question(tmp_path):
    audit = verify.Coverage({PATH: 0}, {})
    audit.opened(ReplayClient(Cassette(source=verify.ROOT / PATH)))
    assert audit.report(tmp_path) == 1
    audit.finished("question", {}, "refused")
    assert audit.report(tmp_path) == 0
    with pytest.raises(RuntimeError, match="disabled"):
        audit.embed()
    assert audit.report(tmp_path) == 1


def test_digest_failure_and_unconsumed_or_missing_retries(tmp_path):
    kwargs = dict(model="m", messages=[], options={})
    key = request_key(**kwargs)
    entry = Entry(**vars(key), digest="build", reply="", done_reason=None)
    cassette = Cassette([entry, entry], source=verify.ROOT / PATH)
    with pytest.raises(ValueError, match="digest"):
        verify.Coverage({PATH: 2}, {"m": "other"}).opened(ReplayClient(cassette))
    audit = verify.Coverage({PATH: 2}, {"m": "build"})
    token = replay_observer.set(audit)
    try:
        replay = ReplayClient(cassette)
        replay.entry_for(**kwargs)
        with pytest.raises(ValueError, match="unconsumed"):
            audit.finished("question", {}, "answered")
        replay.entry_for(**kwargs)
        with pytest.raises(CassetteMiss):
            replay.entry_for(**kwargs)
        assert audit.report(tmp_path) == 1
    finally:
        replay_observer.reset(token)
