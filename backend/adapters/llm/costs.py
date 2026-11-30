"""Estimated cost of a call in paise. Local and free-tier calls cost the user nothing."""

from __future__ import annotations

from backend.adapters.llm.providers import Policy

# Used when LiteLLM has no price for a paid model, so the spend cap still works.
FALLBACK_USD_PER_M_IN = 1.0
FALLBACK_USD_PER_M_OUT = 4.0


def cost_paise(model: str, tokens_in: int, tokens_out: int, policy: Policy, usd_inr: float) -> int:
    if policy is not Policy.PAID:
        return 0
    try:
        import litellm

        usd_in, usd_out = litellm.cost_per_token(  # type: ignore[attr-defined]
            model=model, prompt_tokens=tokens_in, completion_tokens=tokens_out
        )
        usd = float(usd_in) + float(usd_out)
    except Exception:
        usd = (tokens_in * FALLBACK_USD_PER_M_IN + tokens_out * FALLBACK_USD_PER_M_OUT) / 1e6
    return max(1, round(usd * usd_inr * 100)) if usd > 0 else 0
