"""Checkpointed eval runs (evals/progress.py): the parts that need no run."""

import errno
import subprocess
from pathlib import Path

import httpx
import psycopg
import pytest

import llm
from evals import finance_run, history, progress, routing_eval
from evals import run as runner


def run(**changes) -> dict:
    base = progress.fingerprint(
        kind="run", models=["m"], units=["m/d01", "m/d02"], dataset="h",
        digests={"m": "sha256:1"},
    )  # fmt: skip
    return {**base, **changes}


def test_a_started_run_is_refused_a_second_start_and_resumed_as_is(tmp_path):
    p = progress.Progress.open("x", run(), resume=False, root=tmp_path, out=print)
    p.save("m/d01", {"a": 1}, seconds=3, end="verified")
    with pytest.raises(progress.ResumeRefused, match="already has progress"):
        progress.Progress.open("x", run(), resume=False, root=tmp_path)
    again = progress.Progress.open("x", run(), resume=True, root=tmp_path)
    assert again.load("m/d01") == {"a": 1} and again.load("m/d02") is None
    assert again.finished() == ["m/d01"]
    again.finish()
    assert not (tmp_path / "x").exists()


def test_a_resume_names_what_changed(tmp_path):
    progress.Progress.open("x", run(), resume=False, root=tmp_path)
    changed = run(digests={"m": "sha256:2"}, units=["m/d01"])
    with pytest.raises(progress.ResumeRefused) as info:
        progress.Progress.open("x", changed, resume=True, root=tmp_path)
    assert "model digests" in str(info.value) and "units to run" in str(info.value)


@pytest.mark.parametrize(
    "environ, words",
    [
        ({"OLLAMA_HOST": "http://10.0.0.9:11434"}, "model providers"),
        ({"INTELLIDOCS_PRIMARY_EXTRA_BODY": '{"top_k": 5}'}, "model providers"),
        ({"INTELLIDOCS_PRIMARY_RPM": "7"}, "model providers"),
    ],
)
def test_a_changed_provider_or_its_settings_refuses_a_resume(
    tmp_path, monkeypatch, environ, words
):
    for name in (
        "OLLAMA_HOST",
        "INTELLIDOCS_PRIMARY_EXTRA_BODY",
        "INTELLIDOCS_PRIMARY_RPM",
    ):
        monkeypatch.delenv(name, raising=False)
    p = progress.Progress.open("x", run(), resume=False, root=tmp_path)
    p.save("m/d01", {"from": "old provider"}, seconds=1, end="verified")
    assert progress.Progress.open("x", run(), resume=True, root=tmp_path)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    with pytest.raises(progress.ResumeRefused, match=words):
        progress.Progress.open("x", run(), resume=True, root=tmp_path)


def test_a_fingerprint_key_with_no_words_is_still_compared(tmp_path):
    progress.Progress.open("x", run(), resume=False, root=tmp_path)
    with pytest.raises(progress.ResumeRefused, match="'new_part'"):
        progress.Progress.open("x", run(new_part=1), resume=True, root=tmp_path)


def test_nothing_to_resume_is_refused(tmp_path):
    with pytest.raises(progress.ResumeRefused, match="no run named"):
        progress.Progress.open("nope", run(), resume=True, root=tmp_path)


def test_a_unit_file_is_written_whole(tmp_path):
    p = progress.Progress.open("x", run(), resume=False, root=tmp_path)
    p.save("m/d01", {"a": 1}, seconds=1, end=None)
    files = sorted(f.name for f in (p.directory / "units").iterdir())
    assert len(files) == 1  # no temporary file left behind
    assert files[0].startswith("m_d01-") and files[0].endswith(".json")
    with pytest.raises(ValueError):
        p.save("m/d99", {}, seconds=1, end=None)


def test_the_progress_line_gives_the_time_left():
    line = progress.progress_line("m/d01", 600, "verified", 4, [600, 540])
    assert line == "m/d01: 600 s, verified; 4 units left, about 38 min left"
    assert "left," not in progress.progress_line("m/d02", 5, None, 0, [5])


class _FileLike:
    """A stdout redirected to a file: it holds what it is given until flushed."""

    def __init__(self):
        self.pending, self.flushed = "", ""

    def write(self, text):
        self.pending += text

    def flush(self):
        self.flushed, self.pending = self.flushed + self.pending, ""


def test_a_progress_line_reaches_a_redirected_stdout_at_once(tmp_path, monkeypatch):
    out = _FileLike()
    monkeypatch.setattr("sys.stdout", out)
    p = progress.Progress.open("x", run(), resume=False, root=tmp_path)
    p.save("m/d01", {"a": 1}, seconds=3, end="verified")
    assert out.flushed.startswith("m/d01: 3 s, verified; 1 units left")
    assert out.pending == ""


@pytest.mark.parametrize(
    "error, stops",
    [
        (llm.ModelUnavailableError("off"), True),
        (llm.ModelsDownError("down"), True),
        (psycopg.OperationalError("connection lost"), True),
        (OSError(errno.ENOSPC, "No space left on device"), True),
        (llm.ModelOutputError("bad output"), False),
        (llm.OutputCappedError("capped"), False),
        (ValueError("a bad parse"), False),
        (httpx.ReadTimeout("slow"), False),  # only through llm, as ModelsDownError
    ],
)
def test_infrastructure_errors_are_told_from_document_errors(error, stops):
    assert progress.is_infrastructure(error) is stops


def test_an_infrastructure_cause_is_found_behind_a_wrapper():
    try:
        try:
            raise llm.ModelsDownError("down")
        except llm.ModelsDownError as e:
            raise RuntimeError("node failed") from e
    except RuntimeError as wrapped:
        with pytest.raises(progress.RunStopped):
            progress.stop_if_infrastructure(wrapped)


def test_the_code_fingerprint_ignores_eval_outputs(monkeypatch):
    status = " M scripts/src/llm.py\n?? scripts/evals/cassettes/m/d01.json\n"
    outputs_only = (
        "?? scripts/evals/cassettes/m/d01.json\n?? scripts/evals/reports/x/\n"
        "?? scripts/evals/finance/cassettes/m/f01.json\n"
        "?? scripts/evals/routing/cassettes/m/r01.json\n"
    )

    def git(status_text):
        def fake(*args):
            if args[0] == "status":
                return status_text
            return "abc\n" if args[0] == "rev-parse" else ""

        return fake

    monkeypatch.setattr(progress, "_git", git(outputs_only))
    clean = progress.code_fingerprint()
    assert clean["dirty"] is False
    monkeypatch.setattr(progress, "_git", git(""))
    assert progress.code_fingerprint() == clean
    monkeypatch.setattr(progress, "_git", git(status))
    assert progress.code_fingerprint()["dirty"] is True


def test_every_folder_an_eval_writes_to_is_an_output():
    """A run that records into a folder left out could never be resumed."""
    root = Path(progress.__file__).resolve().parents[3]
    written = [
        runner.CASSETTE_DIR, history.HISTORY_DIR, history.REPORTS_DIR,
        finance_run.CASSETTE_DIR, finance_run.HISTORY_DIR, finance_run.REPORTS_DIR,
        routing_eval.CASSETTE_DIR, routing_eval.REPORT_DIR,
    ]  # fmt: skip
    for folder in written:
        path = folder.resolve().relative_to(root).as_posix() + "/"
        assert progress.is_output(path), path
    for path in (
        "scripts/evals/dataset/manifest.json", "scripts/evals/routing/heldout.json",
        "scripts/src/evals/history.py", "scripts/evals/cassettes.json",
    ):  # fmt: skip
        assert not progress.is_output(path), path


def test_git_s_diff_leaves_the_same_folders_out(tmp_path, monkeypatch):
    """The pathspecs, read by git itself, agree with is_output."""
    files = ["a.py", "scripts/evals/cassettes/m/d01.json",
             "scripts/evals/finance/cassettes/m/i01.json",
             "scripts/evals/finance/history/h.jsonl",
             "scripts/evals/finance/dataset/i01.json"]  # fmt: skip
    for f in files:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("1")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True, capture_output=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    for f in files:
        (tmp_path / f).write_text("2")
    out = subprocess.run(
        [*git, "diff", "--name-only", "HEAD", "--", ".", *progress._EXCLUDES],
        check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    assert out == [f for f in sorted(files) if not progress.is_output(f)]


def test_both_models_unreachable_raise_models_down(model_client):
    model_client.replies[llm.PRIMARY_MODEL] = [ConnectionError("refused")]
    model_client.replies[llm.FALLBACK_MODEL] = [httpx.ConnectError("refused")]
    with pytest.raises(llm.ModelsDownError):
        llm.chat([{"role": "user", "content": "x"}], max_tokens=5)


def test_a_bad_request_on_one_model_is_not_an_outage(model_client):
    import ollama

    model_client.replies[llm.PRIMARY_MODEL] = [ConnectionError("refused")]
    model_client.replies[llm.FALLBACK_MODEL] = [ollama.ResponseError("bad", 400)]
    with pytest.raises(llm.ModelOutputError) as info:
        llm.chat([{"role": "user", "content": "x"}], max_tokens=5)
    assert not isinstance(info.value, llm.ModelsDownError)


def test_units_whose_names_make_one_file_name_are_two_units(tmp_path):
    units = ["m:1/d01", "m_1/d01", "M_1/d01"]
    p = progress.Progress.open("x", run(units=units), resume=False, root=tmp_path)
    p.save(units[0], {"a": 1}, seconds=1, end=None)
    assert p.finished() == units[:1]
    assert p.load(units[1]) is None and p.load(units[2]) is None


def test_a_file_kept_for_another_unit_is_not_loaded(tmp_path):
    p = progress.Progress.open("x", run(), resume=False, root=tmp_path)
    progress.write_atomic(p._path("m/d01"), {"unit": "m/d02", "data": {"a": 1}})
    assert p.load("m/d01") is None and p.finished() == []
