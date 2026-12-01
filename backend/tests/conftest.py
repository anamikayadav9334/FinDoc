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
    # LiteLLM loads .env into os.environ on import, so drop every setting it may have set.
    import os

    for name in list(os.environ):
        if name.startswith(("FINDOC_", "LLM_", "OLLAMA_")) or name.endswith("_API_KEY"):
            monkeypatch.delenv(name, raising=False)
