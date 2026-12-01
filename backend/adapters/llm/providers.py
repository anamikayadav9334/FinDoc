"""Configured models, their router tier and their data policy."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from backend.config import Mode, Settings


class Policy(StrEnum):
    LOCAL = "local"  # runs on this computer: real bills allowed
    PAID = "paid"  # user's own billed key (confirmed): masked real bills allowed
    FREE_HOSTED = "free_hosted"  # free tier: synthetic bills only


LOCAL_PREFIXES = {"ollama", "ollama_chat"}
DEFAULT_HOSTED_MODEL = "gemini/gemini-2.5-flash"  # Real + paid: price known, spend cap exact
DEFAULT_DEMO_MODEL = "gemini/gemini-3.1-flash-lite"  # Demo: larger free quota
DEFAULT_LOCAL_VISION_MODEL = "ollama/qwen2.5vl:7b"


@dataclass(frozen=True)
class Provider:
    model: str  # LiteLLM model string, e.g. "gemini/gemini-2.5-flash"
    tier: int
    policy: Policy
    timeout: float
    api_key: str | None = None
    api_base: str | None = None

    @property
    def prefix(self) -> str:
        return provider_prefix(self.model)

    @property
    def is_local(self) -> bool:
        return self.policy is Policy.LOCAL


def provider_prefix(model: str) -> str:
    if "/" in model:
        return model.split("/", 1)[0].lower()
    return "openai" if model.startswith(("gpt", "o1", "o3", "o4")) else model.lower()


def parse_policies(raw: str) -> dict[str, Policy]:
    out: dict[str, Policy] = {}
    for part in raw.split(","):
        if "=" in part:
            name, value = (x.strip().lower() for x in part.split("=", 1))
            if name and value in Policy._value2member_map_:
                out[name] = Policy(value)
    return out


def policy_for(model: str, settings: Settings) -> Policy:
    """Local models are always `local`. A hosted provider is `paid` only if configured as
    paid AND the user confirmed the key is billed; otherwise it is treated as free."""
    prefix = provider_prefix(model)
    if prefix in LOCAL_PREFIXES:
        return Policy.LOCAL
    configured = parse_policies(settings.llm_provider_policy).get(prefix, Policy.FREE_HOSTED)
    if configured is Policy.PAID and not settings.paid_api_confirmed_at:
        return Policy.FREE_HOSTED
    return Policy.FREE_HOSTED if configured is Policy.LOCAL else configured


def _api_key(prefix: str, settings: Settings) -> str | None:
    secret = {"gemini": settings.gemini_api_key, "openai": settings.openai_api_key}.get(prefix)
    return secret.get_secret_value() if secret is not None else None


def main_model(settings: Settings) -> str:
    if settings.findoc_mode is Mode.PRIVATE_REAL:
        return settings.llm_private_model or settings.llm_main_model or DEFAULT_LOCAL_VISION_MODEL
    if settings.llm_main_model:
        return settings.llm_main_model
    if settings.findoc_mode is Mode.DEMO:
        if settings.gemini_api_key:
            return DEFAULT_DEMO_MODEL
        if not settings.openai_api_key:
            return settings.llm_tier1_model  # no key: run the demo on the local model
    return DEFAULT_HOSTED_MODEL


def make_provider(model: str, tier: int, settings: Settings) -> Provider:
    policy = policy_for(model, settings)
    prefix = provider_prefix(model)
    return Provider(
        model=model,
        tier=tier,
        policy=policy,
        timeout=settings.llm_timeout_local_s
        if policy is Policy.LOCAL
        else settings.llm_timeout_hosted_s,
        api_key=_api_key(prefix, settings),
        api_base=settings.ollama_url if prefix in LOCAL_PREFIXES else None,
    )


def tiers(settings: Settings) -> dict[int, Provider]:
    """Tier 1: local small model. Tier 2: main model. Tier 3: stronger model, only on
    failure, and never in Private mode."""
    out = {
        1: make_provider(settings.llm_tier1_model, 1, settings),
        2: make_provider(main_model(settings), 2, settings),
    }
    if settings.llm_strong_model and settings.findoc_mode is not Mode.PRIVATE_REAL:
        out[3] = make_provider(settings.llm_strong_model, 3, settings)
    return out
