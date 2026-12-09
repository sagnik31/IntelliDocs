"""
Desktop mode (INTELLIDOCS_MODE=desktop): the AI service runs only the two
evaluated models on Ollama on this machine, whatever the environment
says, and tells the About page which model builds it has. See
docs/adr/0014-desktop-release.md.
"""

import json

import pytest
from fastapi.testclient import TestClient

import config
import insights_service as service
import llm
from evals import history

UNUSED_URL = "postgres://intellidocs_ai@localhost:5432/unused"
TOKEN = "t" * 32
DESKTOP = {"INTELLIDOCS_MODE": "desktop"}
MODELS = dict(llm.DESKTOP_MODELS)


def test_outside_desktop_mode_the_check_does_nothing():
    llm.require_desktop_local({"INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, MODELS)
    llm.require_desktop_local({}, {"primary": "llama3", "fallback": "x"})


@pytest.mark.parametrize(
    "environ",
    [DESKTOP, DESKTOP | {"OLLAMA_HOST": "127.0.0.1:11500"},
     DESKTOP | {"INTELLIDOCS_PRIMARY_PROVIDER": "ollama"},
     {"INTELLIDOCS_MODE": "Desktop"}],
)  # fmt: skip
def test_desktop_mode_starts_with_both_models_on_local_ollama(environ):
    llm.require_desktop_local(environ, MODELS)


@pytest.mark.parametrize(
    "extra, models, says",
    [
        ({"INTELLIDOCS_PRIMARY_PROVIDER": "nvidia"}, MODELS, "PRIMARY_PROVIDER"),
        ({"INTELLIDOCS_FALLBACK_PROVIDER": "openai"}, MODELS, "FALLBACK_PROVIDER"),
        ({"INTELLIDOCS_FALLBACK_BASE_URL": "http://127.0.0.1:8000/v1"}, MODELS,
         "FALLBACK_BASE_URL"),
        ({"INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1", "INTELLIDOCS_ENV": "dev"}, MODELS,
         "SYNTHETIC_DEPLOYMENT"),
        ({"OLLAMA_HOST": "http://192.168.1.20:11434"}, MODELS, "OLLAMA_HOST"),
        ({}, {"primary": "qwen3.5:9b", "fallback": "gemma4:e2b"}, "primary model"),
        ({}, {"primary": "qwen3.5:4b", "fallback": "qwen3.5:4b"}, "fallback model"),
        ({}, MODELS | {"router": "nomic-embed-text"}, "router model"),
    ],
)  # fmt: skip
def test_desktop_mode_refuses_anything_else(extra, models, says):
    with pytest.raises(llm.ModelHostError, match=says):
        llm.require_desktop_local(DESKTOP | extra, models)


def test_desktop_mode_runs_the_router_model_too():
    llm.require_desktop_local(DESKTOP, MODELS | {"router": "all-minilm"})
    llm.require_desktop_local(DESKTOP, MODELS | {"router": "all-minilm:latest"})


def test_the_service_refuses_to_start_in_desktop_mode_with_a_cloud_provider(
    monkeypatch,
):
    # A synthetic dev deployment would let the ordinary check through: the
    # desktop check must stop it anyway.
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", "")
    for key, value in {
        "DATABASE_URL": UNUSED_URL,
        "INTERNAL_API_TOKEN": TOKEN,
        "INTELLIDOCS_WORKER": "0",
        "INTELLIDOCS_MODE": "desktop",
        "INTELLIDOCS_ENV": "dev",
        "INTELLIDOCS_SYNTHETIC_DEPLOYMENT": "1",
        "INTELLIDOCS_PRIMARY_PROVIDER": "nvidia",
    }.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(llm.ModelHostError, match="desktop mode"):
        with TestClient(service.app):
            pass


@pytest.fixture
def started(monkeypatch, tmp_path):
    """The service started without its worker, its resources in tmp_path."""
    monkeypatch.setattr(service, "INTERNAL_API_TOKEN", "")
    monkeypatch.setattr(config, "LOG_FILE", str(tmp_path / "logs" / "ai.jsonl"))
    monkeypatch.setattr(config, "RESOURCE_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", UNUSED_URL)
    monkeypatch.setenv("INTERNAL_API_TOKEN", TOKEN)
    monkeypatch.setenv("INTELLIDOCS_WORKER", "0")
    with TestClient(service.app) as client:
        yield client


def models_of(client):
    r = client.get("/internal/models", headers={"X-Internal-Token": TOKEN})
    assert r.status_code == 200
    return r.json()


def test_the_models_route_needs_the_internal_token(started):
    assert started.get("/internal/models").status_code == 401


def test_the_models_route_compares_each_build_with_the_evaluated_one(
    started, monkeypatch, tmp_path
):
    primary, fallback = config.PRIMARY_MODEL, config.FALLBACK_MODEL
    (tmp_path / "evaluated-models.json").write_text(
        json.dumps({"run": "x", "models": {primary: "aaa", fallback: "bbb"}})
    )
    monkeypatch.setattr(llm, "installed_models", lambda: {primary: "aaa"})
    got = models_of(started)
    assert got["ollama_reachable"] is True
    by_role = {m["role"]: m for m in got["models"]}
    assert by_role["primary"] == {
        "role": "primary", "name": primary, "installed": True, "digest": "aaa",
        "evaluated_digest": "aaa", "evaluated_build": True,
    }  # fmt: skip
    assert by_role["fallback"]["installed"] is False
    assert by_role["fallback"]["evaluated_build"] is None

    monkeypatch.setattr(
        llm, "installed_models", lambda: {primary: "zzz", f"{fallback}:latest": "bbb"}
    )
    by_role = {m["role"]: m for m in models_of(started)["models"]}
    assert by_role["primary"]["evaluated_build"] is False  # shown, not blocked
    assert by_role["fallback"]["evaluated_build"] is True


def test_the_router_model_is_listed_and_not_yet_evaluated(started, monkeypatch):
    router = config.ROUTER_MODEL
    monkeypatch.setattr(llm, "installed_models", lambda: {f"{router}:latest": "ccc"})
    by_role = {m["role"]: m for m in models_of(started)["models"]}
    assert by_role["router"]["name"] == router
    assert by_role["router"]["installed"] is True
    # No live eval has recorded its digest: not known, never blocked.
    assert by_role["router"]["evaluated_build"] is None


def test_without_ollama_or_the_evaluated_file_nothing_is_guessed(started, monkeypatch):
    monkeypatch.setattr(llm, "installed_models", lambda: None)
    got = models_of(started)
    assert got["ollama_reachable"] is False
    for m in got["models"]:
        assert m["installed"] is False and m["digest"] is None
        assert m["evaluated_digest"] is None and m["evaluated_build"] is None


def test_installed_models_is_none_when_ollama_fails(monkeypatch):
    class Down:
        def list(self):
            raise ConnectionError("refused")

    monkeypatch.setattr(llm, "_client", Down())
    assert llm.installed_models() is None


def test_the_evaluated_models_come_from_the_latest_e2e_run(tmp_path):
    def entry(name, at, stage, tier, digests):
        (tmp_path / f"{name}.json").write_text(json.dumps({
            "label": name, "generated_at": at, "mode": "live", "stage": stage,
            "tier": tier, "digests": digests,
        }))  # fmt: skip

    assert history.evaluated_models(tmp_path) == {"run": None, "models": {}}
    entry("old", "2026-01-01", "e2e", None, {"qwen3.5:4b": "old"})
    entry("new", "2026-02-01", "e2e", "regression", {"qwen3.5:4b": "new", "x": None})
    entry("heavy", "2026-03-01", "e2e", "heavy", {"qwen3.5:4b": "heavy"})
    entry("vision", "2026-04-01", "vision", None, {"qwen3.5:4b": "vision"})
    assert history.evaluated_models(tmp_path) == {
        "run": "new", "models": {"qwen3.5:4b": "new"},
    }  # fmt: skip
