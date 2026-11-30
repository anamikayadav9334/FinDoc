"""AI connection test and usage totals."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from backend.adapters.llm.prompts import load_prompt
from backend.adapters.llm.providers import tiers
from backend.adapters.llm.router import LlmRouter, LlmUnavailable
from backend.adapters.llm.router import Request as LlmRequest
from backend.config import Settings

router = APIRouter(prefix="/api/llm")

TEST_TEXT = "FinDoc connection test. Sample bill: 2 x Masala Dosa 180.00, Total 189.00."


def _llm(request: Request) -> LlmRouter:
    llm: LlmRouter = request.app.state.llm
    return llm


@router.get("/providers")
def providers(request: Request) -> list[dict[str, Any]]:
    settings: Settings = request.app.state.effective_settings()
    return [
        {"tier": p.tier, "model": p.model, "policy": p.policy.value, "has_key": bool(p.api_key)}
        for p in tiers(settings).values()
    ]


@router.post("/test")
def connection_test(request: Request) -> dict[str, Any]:
    """Send a tiny FAKE bill to the main model (no cache) and report pass/fail."""
    settings: Settings = request.app.state.effective_settings()
    prompt = load_prompt("connection_test", settings.prompts_dir)
    from pydantic import BaseModel

    class Reply(BaseModel):
        ok: bool

    req = LlmRequest(
        task="connection_test", prompt=prompt, values={"document": TEST_TEXT},
        is_synthetic=True, tier=2, schema=Reply, escalate=False, use_cache=False,
    )  # fmt: skip
    try:
        result = _llm(request).complete(req)
    except LlmUnavailable as exc:
        raise HTTPException(502, {"message": str(exc), "reasons": exc.reasons}) from exc
    return {"ok": True, "model": result.model, "policy": result.policy.value}


@router.get("/usage")
def usage(request: Request) -> dict[str, Any]:
    return _llm(request).month_usage()
