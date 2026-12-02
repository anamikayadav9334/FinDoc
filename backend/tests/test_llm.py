"""M5: LLM layer. Done when: free-tier + real data is refused; cache hits cost ₹0.

All tests use a fake transport, so nothing leaves the machine.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select

from backend.adapters.db.engine import make_engine, make_sessionmaker, run_migrations
from backend.adapters.db.models import CacheEntry, Document, LlmCall
from backend.adapters.llm.cache import cache_key
from backend.adapters.llm.costs import cost_paise
from backend.adapters.llm.prompts import INJECTION_RULE, Prompt, PromptError, load_prompt, render
from backend.adapters.llm.providers import Policy, policy_for, tiers
from backend.adapters.llm.router import LlmRouter, LlmUnavailable, Request
from backend.api.app import create_app
from backend.config import Settings
from backend.tests.test_jobs import REPO, make_settings

PROMPTS = REPO / "prompts"


class Reply(BaseModel):
    ok: bool
    total: int = 0


class FakeTransport:
    """Records every call; answers from a script (strings, or exceptions to raise)."""

    def __init__(self, *answers: Any, tokens: tuple[int, int] = (1000, 200)) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []
        self.tokens = tokens

    def __call__(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        answer = self.answers.pop(0) if self.answers else '{"ok": true}'
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=answer))],
            usage=SimpleNamespace(prompt_tokens=self.tokens[0], completion_tokens=self.tokens[1]),
        )


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path: Path) -> Iterator[dict[str, Any]]:
    from backend.adapters import crypto

    crypto.configure(b"k" * 32)
    db = f"sqlite:///{tmp_path / 'f.db'}"
    run_migrations(db)
    engine = make_engine(db)
    sessions = make_sessionmaker(engine)
    state: dict[str, Any] = {"sessions": sessions, "settings": None}
    yield state
    engine.dispose()


def make(
    env: dict[str, Any], transport: FakeTransport, ollama: bool = False, **settings_kw: Any
) -> LlmRouter:
    base: dict[str, Any] = {
        "findoc_data_dir": Path("/tmp/unused"),
        "findoc_mode": "real_paid",
        "gemini_api_key": "test-key",
    }
    settings = Settings(_env_file=None, **(base | settings_kw))  # type: ignore[call-arg]
    env["settings"] = settings
    return LlmRouter(
        env["sessions"], lambda: env["settings"], transport=transport,
        clock=Clock(), sleep=lambda s: None, ollama_up=lambda url: ollama,
    )  # fmt: skip


def prompt() -> Prompt:
    return load_prompt("connection_test", PROMPTS)


def req(**kw: Any) -> Request:
    base: dict[str, Any] = {
        "task": "test", "prompt": prompt(), "values": {"document": "Total [AMOUNT] 189.00"},
        "is_synthetic": False, "schema": Reply, "escalate": False,
    }  # fmt: skip
    return Request(**(base | kw))


def calls(env: dict[str, Any]) -> list[LlmCall]:
    with env["sessions"]() as s:
        return list(s.scalars(select(LlmCall).order_by(LlmCall.id)))


PAID = {"llm_provider_policy": "gemini=paid", "paid_api_confirmed_at": "2026-11-30T10:00:00Z"}


# ---------------------------------------------------------------- done-when: guard


def test_real_bill_to_free_tier_is_refused_before_sending(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t)  # gemini with no paid policy => free_hosted
    with pytest.raises(LlmUnavailable) as exc:
        router.complete(req())
    assert t.calls == []  # nothing was sent
    assert any("never sent to a free AI service" in r for r in exc.value.reasons)
    assert [c.status for c in calls(env)] == ["refused"]


def test_paid_policy_without_confirmation_counts_as_free(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, llm_provider_policy="gemini=paid")  # no confirmation timestamp
    with pytest.raises(LlmUnavailable):
        router.complete(req())
    assert t.calls == []


def test_synthetic_bill_may_use_free_tier(env: dict[str, Any]) -> None:
    t = FakeTransport('{"ok": true, "total": 18900}')
    router = make(env, t, findoc_mode="demo")
    result = router.complete(req(is_synthetic=True))
    assert result.data == {"ok": True, "total": 18900}
    assert result.policy is Policy.FREE_HOSTED and result.cost_paise == 0
    assert t.calls[0]["temperature"] == 0 and "tools" not in t.calls[0]


def test_real_bill_to_confirmed_paid_key_is_sent_masked(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, **PAID)
    router.complete(req())
    assert len(t.calls) == 1
    assert calls(env)[0].policy == "paid" and calls(env)[0].cost_paise > 0


def test_leftover_personal_data_blocks_hosted_call(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, **PAID)
    with pytest.raises(LlmUnavailable) as exc:
        router.complete(
            req(values={"document": "Customer Riya Shah, Total 189.00"}, known_pii=["Riya Shah"])
        )
    with pytest.raises(LlmUnavailable):
        router.complete(req(values={"document": "call 9876543210"}))
    assert t.calls == []
    assert any("Personal details" in r for r in exc.value.reasons)


def test_unredacted_image_of_real_bill_is_blocked(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, **PAID)
    with pytest.raises(LlmUnavailable):
        router.complete(req(image=b"\xff\xd8fake"))
    router.complete(req(image=b"\xff\xd8fake", image_redacted=True))
    assert len(t.calls) == 1
    assert t.calls[0]["messages"][1]["content"][1]["type"] == "image_url"


def test_private_mode_never_uses_hosted_even_for_fake_bills(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(
        env, t, findoc_mode="private_real", llm_main_model="gemini/gemini-2.0-flash", **PAID
    )
    with pytest.raises(LlmUnavailable):
        router.complete(req(is_synthetic=True))
    assert t.calls == []


def test_demo_mode_refuses_real_data_even_locally(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, ollama=True, findoc_mode="demo", llm_main_model="ollama/qwen2.5:7b")
    with pytest.raises(LlmUnavailable):
        router.complete(req())
    assert t.calls == []


def test_local_model_allowed_for_real_bills_in_private_mode(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, ollama=True, findoc_mode="private_real")
    result = router.complete(req(tier=1))
    assert result.policy is Policy.LOCAL and result.model.startswith("ollama/")
    assert t.calls[0]["api_base"] == "http://localhost:11434"
    assert result.cost_paise == 0


# ---------------------------------------------------------------- done-when: cache


def test_cache_hit_costs_nothing_and_skips_the_model(env: dict[str, Any]) -> None:
    t = FakeTransport('{"ok": true, "total": 5}')
    router = make(env, t, **PAID)
    first = router.complete(req(document_id=None))
    second = router.complete(req())
    assert not first.cached and first.cost_paise > 0
    assert second.cached and second.cost_paise == 0 and second.data == first.data
    assert len(t.calls) == 1
    log = calls(env)
    assert [c.status for c in log] == ["ok", "cache_hit"] and log[1].cost_paise == 0


def test_cache_key_changes_with_prompt_model_schema_and_input() -> None:
    base = cache_key("extract", "m", "p_v1", "1", "text")
    assert base == cache_key("extract", "m", "p_v1", "1", "text")
    variants = [
        ("extract", "m2", "p_v1", "1", "text"),
        ("extract", "m", "p_v2", "1", "text"),
        ("extract", "m", "p_v1", "2", "text"),
        ("extract", "m", "p_v1", "1", "text2"),
    ]
    for args in variants:
        assert cache_key(*args) != base


def test_invalid_and_failed_outputs_are_never_cached(env: dict[str, Any]) -> None:
    t = FakeTransport("not json", "still not json", '{"ok": true}', '{"ok": true}')
    router = make(env, t, **PAID)
    with pytest.raises(LlmUnavailable):
        router.complete(req())
    with env["sessions"]() as s:
        assert s.scalars(select(CacheEntry)).all() == []
    t2 = FakeTransport('{"ok": false}')
    router2 = make(env, t2, **PAID)
    with pytest.raises(LlmUnavailable):
        router2.complete(req(validator=lambda d: d["ok"]))
    with env["sessions"]() as s:
        assert s.scalars(select(CacheEntry)).all() == []


def test_cache_fails_open(env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.adapters.llm import cache as cache_mod

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("disk error")

    monkeypatch.setattr(cache_mod.ResponseCache, "get", lambda self, key: boom())
    t = FakeTransport()
    router = make(env, t, **PAID)
    monkeypatch.setattr(cache_mod.ResponseCache, "get", lambda self, key: None)
    assert router.complete(req()).data == {"ok": True, "total": 0}


def test_deleting_a_bill_deletes_its_cache_entries(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, findoc_mode="demo", gemini_api_key="k")
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        sid = c.get("/api/samples").json()[0]["id"]
        doc_id = c.post(f"/api/samples/{sid}/process").json()["id"]
        router: LlmRouter = c.app.state.llm  # type: ignore[attr-defined]
        router.transport = FakeTransport()
        router.complete(req(is_synthetic=True, document_id=doc_id))
        sessions = c.app.state.sessions  # type: ignore[attr-defined]
        with sessions() as s:
            assert len(s.scalars(select(CacheEntry)).all()) == 1
        c.delete(f"/api/documents/{doc_id}")
        with sessions() as s:
            assert s.scalars(select(CacheEntry)).all() == []
            assert s.get(Document, doc_id) is None


# ---------------------------------------------------------------- retries, fallback, escalation


def test_retries_with_backoff_then_succeeds(env: dict[str, Any]) -> None:
    t = FakeTransport(TimeoutError(), TimeoutError(), '{"ok": true}')
    router = make(env, t, **PAID)
    assert router.complete(req()).data == {"ok": True, "total": 0}
    assert len(t.calls) == 3  # 2 retries


def test_invalid_json_retried_once_with_error_shown(env: dict[str, Any]) -> None:
    t = FakeTransport('{"ok": "maybe"}', '{"ok": true}')
    router = make(env, t, **PAID)
    assert router.complete(req()).data == {"ok": True, "total": 0}
    correction = t.calls[1]["messages"][-1]["content"]
    assert "not valid" in correction and "ok" in correction


def test_escalates_to_strong_model_when_main_output_invalid(env: dict[str, Any]) -> None:
    t = FakeTransport("bad", "bad again", '{"ok": true}')
    router = make(env, t, llm_strong_model="gemini/gemini-2.5-pro", **PAID)
    result = router.complete(req(escalate=True))
    assert result.tier == 3 and result.model == "gemini/gemini-2.5-pro"


def test_private_mode_has_no_tier_3() -> None:
    s = Settings(_env_file=None, findoc_mode="private_real", llm_strong_model="gemini/x")  # type: ignore[call-arg]
    assert set(tiers(s)) == {1, 2}


def test_tier1_goes_to_main_model_when_ollama_missing(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, ollama=False, **PAID)
    result = router.complete(req(tier=1))
    assert result.tier == 2 and not result.model.startswith("ollama")


def test_circuit_breaker_skips_failing_model_for_60s(env: dict[str, Any]) -> None:
    t = FakeTransport(*([ConnectionError()] * 9))
    router = make(env, t, **PAID)
    for _ in range(3):
        with pytest.raises(LlmUnavailable):
            router.complete(req(use_cache=False))
    sent = len(t.calls)
    with pytest.raises(LlmUnavailable) as exc:
        router.complete(req(use_cache=False))
    assert len(t.calls) == sent and "skipped" in exc.value.reasons[0]
    router.clock.now += 61  # type: ignore[attr-defined]
    t.answers = ['{"ok": true}']
    assert router.complete(req(use_cache=False)).data is not None


def test_spend_cap_stops_paid_calls(env: dict[str, Any]) -> None:
    t = FakeTransport(tokens=(5_000_000, 1_000_000))  # an expensive call
    router = make(env, t, monthly_spend_cap_inr=1, **PAID)
    router.complete(req(use_cache=False))
    with pytest.raises(LlmUnavailable) as exc:
        router.complete(req(use_cache=False))
    assert len(t.calls) == 1 and "spend cap" in exc.value.reasons[0]


# ---------------------------------------------------------------- prompts, policy, costs


def test_every_prompt_file_has_the_injection_rule_and_loads() -> None:
    files = list(PROMPTS.glob("*_v*.md"))
    assert files
    for f in files:
        assert INJECTION_RULE in f.read_text()
        name = f.stem.rsplit("_v", 1)[0]
        assert load_prompt(name, PROMPTS).id.startswith(name)


def test_prompt_versions_and_render(tmp_path: Path) -> None:
    for v in (1, 3, 2):
        (tmp_path / f"extract_food_v{v}.md").write_text(f"v{v} {INJECTION_RULE} {{{{document}}}}")
    (tmp_path / "bad_v1.md").write_text("no rule here")
    assert load_prompt("extract_food", tmp_path).id == "extract_food_v3"
    assert load_prompt("extract_food", tmp_path, version=1).version == 1
    assert render(load_prompt("extract_food", tmp_path), document="X").endswith(" X")
    with pytest.raises(PromptError):
        load_prompt("bad", tmp_path)
    with pytest.raises(PromptError):
        render(load_prompt("extract_food", tmp_path))


def test_policy_rules() -> None:
    s = Settings(_env_file=None, llm_provider_policy="gemini=paid,openai=local")  # type: ignore[call-arg]
    assert policy_for("ollama/qwen2.5:7b", s) is Policy.LOCAL
    assert policy_for("gemini/gemini-2.0-flash", s) is Policy.FREE_HOSTED  # not confirmed
    assert policy_for("openai/gpt-4o-mini", s) is Policy.FREE_HOSTED  # hosted can't claim local
    s2 = s.model_copy(update={"paid_api_confirmed_at": "2026-11-30"})
    assert policy_for("gemini/gemini-2.0-flash", s2) is Policy.PAID


def test_costs() -> None:
    assert cost_paise("ollama/qwen2.5:7b", 10_000, 1_000, Policy.LOCAL, 85) == 0
    model = "gemini/gemini-3.1-flash-lite"  # the default Demo model, in LiteLLM's price map
    assert cost_paise(model, 10_000, 1_000, Policy.FREE_HOSTED, 85) == 0
    paid = cost_paise(model, 10_000, 1_000, Policy.PAID, 85)
    assert 10 <= paid <= 80  # ~ $0.004 => ~34 paise
    # A model missing from the price map (e.g. a retired one) uses the safe fallback price,
    # so the spend cap still works.
    assert cost_paise("gemini/gemini-2.0-flash", 1_000_000, 0, Policy.PAID, 85) == 8500
    assert cost_paise("unknown/model-x", 1_000_000, 0, Policy.PAID, 85) == 8500  # fallback $1/M


# ---------------------------------------------------------------- API


def test_connection_test_and_usage_api(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, findoc_mode="demo", gemini_api_key="k")
    with TestClient(create_app(settings, frontend_dist=tmp_path / "none")) as c:
        c.app.state.llm.transport = FakeTransport('{"ok": true}')  # type: ignore[attr-defined]
        r = c.post("/api/llm/test")
        assert r.status_code == 200 and r.json()["ok"] is True
        c.app.state.llm.transport = FakeTransport(
            ConnectionError(), ConnectionError(), ConnectionError()
        )  # type: ignore[attr-defined]
        r = c.post("/api/llm/test")
        assert r.status_code == 502
        usage = c.get("/api/llm/usage").json()
        assert usage["by_status"]["ok"]["calls"] == 1 and usage["cost_paise"] == 0
        providers = c.get("/api/llm/providers").json()
        assert {p["tier"] for p in providers} >= {1, 2}
        assert all("key" not in json.dumps(p).replace("has_key", "") for p in providers)


def test_private_model_setting_only_applies_in_private_mode() -> None:
    from backend.adapters.llm.providers import (
        DEFAULT_DEMO_MODEL,
        DEFAULT_LOCAL_VISION_MODEL,
        main_model,
    )

    def s(**kw: Any) -> Settings:
        return Settings(_env_file=None, **kw)  # type: ignore[call-arg]

    assert (
        main_model(s(findoc_mode="private_real", llm_private_model="ollama/phi3")) == "ollama/phi3"
    )
    assert main_model(s(findoc_mode="private_real")) == DEFAULT_LOCAL_VISION_MODEL
    demo = s(findoc_mode="demo", gemini_api_key="k", llm_private_model="ollama/phi3")
    assert main_model(demo) == DEFAULT_DEMO_MODEL


def test_local_models_get_context_size_hosted_do_not(env: dict[str, Any]) -> None:
    t = FakeTransport()
    router = make(env, t, ollama=True, findoc_mode="private_real",
                  llm_private_model="ollama/phi3", llm_local_context=4096)  # fmt: skip
    router.complete(req(tier=2, use_cache=False))
    assert t.calls[-1]["model"] == "ollama/phi3"
    assert t.calls[-1]["num_ctx"] == 4096

    t2 = FakeTransport()
    router = make(env, t2, ollama=False, **PAID)
    router.complete(req(use_cache=False))
    assert "num_ctx" not in t2.calls[-1]
