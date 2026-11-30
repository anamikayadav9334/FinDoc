"""Tests for a milestone run only that milestone's pipeline steps, unless marked
`full_pipeline` (which then supplies a fake AI model)."""

from __future__ import annotations

import pytest

from backend.config import Settings
from backend.worker import pipeline

EARLY_STEPS = ("intake", "read", "mask")


@pytest.fixture(autouse=True)
def _limit_pipeline(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.node.get_closest_marker("full_pipeline"):
        return
    monkeypatch.setattr(pipeline, "STEPS", [s for s in pipeline.STEPS if s[0] in EARLY_STEPS])


@pytest.fixture(autouse=True)
def _ignore_real_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never read the developer's real .env (it may hold API keys)."""
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
