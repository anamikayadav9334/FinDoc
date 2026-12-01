"""The AI status line must reflect the current mode and whether the local model is usable."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.adapters.llm import router as router_mod
from backend.api import app as app_mod
from backend.api.app import create_app
from backend.startup import check_ai
from backend.tests.test_jobs import make_settings


def _ollama(monkeypatch: pytest.MonkeyPatch, models: set[str] | None) -> None:
    monkeypatch.setattr(router_mod, "ollama_models", lambda url: models)


def test_private_mode_ollama_not_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ollama(monkeypatch, None)
    r = check_ai(make_settings(tmp_path))
    assert r.result == "warn"
    assert "isn't running" in r.message


def test_private_mode_model_not_downloaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ollama(monkeypatch, {"phi3", "mistral"})
    r = check_ai(make_settings(tmp_path, llm_main_model="ollama/qwen2.5vl:7b"))
    assert r.result == "warn"
    assert "ollama pull qwen2.5vl:7b" in r.message


def test_private_mode_model_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ollama(monkeypatch, {"phi3", "phi3:latest"})
    r = check_ai(make_settings(tmp_path, llm_main_model="ollama/phi3"))
    assert r.result == "pass"


def test_status_follows_mode_chosen_in_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup ran in Demo mode with a key; switching to Private must show the Ollama problem."""
    _ollama(monkeypatch, None)
    settings = make_settings(tmp_path, findoc_mode="demo", gemini_api_key="test-key")
    with TestClient(create_app(settings)) as c:
        ai = next(x for x in c.get("/api/status").json()["checks"] if x["name"] == "ai")
        assert ai["result"] == "pass"
        assert c.put("/api/settings", json={"mode": "private_real"}).status_code == 200
        monkeypatch.setattr(app_mod, "AI_CHECK_TTL_S", 0.0)
        ai = next(x for x in c.get("/api/status").json()["checks"] if x["name"] == "ai")
        assert ai["result"] == "warn"
        assert "Ollama" in ai["message"]
