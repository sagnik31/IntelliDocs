"""
Where the AI service finds its prompts and schemas, where it logs, and
which version it reports, when it runs outside a checkout: the desktop
build freezes it with PyInstaller, which moves __file__, so the launcher
names the folders instead. See docs/adr/0014-desktop-release.md.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import config
from observability import versions

SRC = Path(__file__).resolve().parents[1] / "src"


def test_a_checkout_uses_its_own_scripts_folder():
    assert config.resource_dir({}, frozen=False) == config.SCRIPTS_DIR
    assert config.RESOURCE_DIR == config.SCRIPTS_DIR  # the tests run from one


def test_a_named_folder_with_prompts_is_used(tmp_path):
    (tmp_path / "prompt").mkdir()
    got = config.resource_dir({"INTELLIDOCS_RESOURCE_DIR": str(tmp_path)}, frozen=False)
    assert got == str(tmp_path)


@pytest.mark.parametrize("make", ["missing", "no_prompt"])
def test_a_named_folder_without_prompts_stops_the_service(tmp_path, make):
    folder = tmp_path / "res"
    if make == "no_prompt":
        folder.mkdir()
    with pytest.raises(RuntimeError, match="INTELLIDOCS_RESOURCE_DIR"):
        config.resource_dir({"INTELLIDOCS_RESOURCE_DIR": str(folder)}, frozen=False)


def test_a_frozen_build_looks_beside_its_executable(tmp_path):
    exe = tmp_path / "ai-service" / "intellidocs-ai.exe"
    got = config.resource_dir({}, frozen=True, executable=str(exe))
    assert got == str(exe.parent)


def test_a_given_code_version_is_reported_without_a_dirty_flag():
    env = {versions.CODE_VERSION_ENV: "v0.1.0"}
    assert versions.run_code_version(env) == ("v0.1.0", None)


def test_the_service_reads_prompts_and_logs_where_it_is_told(tmp_path):
    """A fresh interpreter, as the launcher starts it: every path follows."""
    res = tmp_path / "resources"
    shutil.copytree(Path(config.SCRIPTS_DIR) / "prompt", res / "prompt")
    marker = "MARKER: the copied prompt"
    classify = res / "prompt" / "medical" / "classify_document.txt"
    classify.write_text(marker, encoding="utf-8")
    log_file = tmp_path / "data" / "logs" / "ai-service.jsonl"
    code = (
        "import json, config\n"
        "from pipeline import prompts\n"
        "from domains.medical.summary import build\n"
        "from domains.medical.record import schemas\n"
        "print(json.dumps({'classify': prompts.prompt('classify_document'),"
        " 'extract': config.EXTRACTION_PROMPT_FILE,"
        " 'overview': str(build.OVERVIEW_PROMPT_FILE),"
        " 'schemas': str(schemas.SCHEMA_DIR), 'log': config.LOG_FILE}))\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("INTELLIDOCS_")}
    env |= {"INTELLIDOCS_RESOURCE_DIR": str(res), "INTELLIDOCS_LOG_FILE": str(log_file)}
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=SRC, env=env, capture_output=True,
        text=True, check=True,
    ).stdout  # fmt: skip
    got = json.loads(out)
    assert got["classify"] == marker
    assert Path(got["extract"]).is_relative_to(res)
    assert Path(got["overview"]).is_relative_to(res)
    assert Path(got["schemas"]) == res / "schemas"
    assert got["log"] == str(log_file)
