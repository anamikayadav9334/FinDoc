# Adding an AI model provider

Every AI call goes through `backend/adapters/llm` (LiteLLM). No other code calls a model.

1. **Pick the model string** LiteLLM understands, e.g. `openai/gpt-4o-mini`, `anthropic/claude-...`, `ollama/llama3.1:8b`. Set it with `LLM_MAIN_MODEL` (or `LLM_TIER1_MODEL` / `LLM_STRONG_MODEL`) in `.env`.
2. **Key:** add the setting to `backend/config.py` (as a `SecretStr`) and map the provider prefix to it in `_api_key()` in `backend/adapters/llm/providers.py`. Keys live only in `.env`; they are never stored in the database or logs.
3. **Data policy:** a hosted provider is treated as `free_hosted` (fake bills only) until the user lists it as `paid` in `LLM_PROVIDER_POLICY` (e.g. `openai=paid`) **and** ticks the paid-account confirmation. Local providers (`ollama/...`) are `local`. Don't weaken this: real bills must never reach a free tier.
4. **Price:** the spend cap uses LiteLLM's bundled price list. A paid model it doesn't know is charged at a deliberately high fallback rate (`backend/adapters/llm/costs.py`), so the cap still protects the user.
5. **Measure** before switching a default: `uv run python -m evals.run_evals --model <provider/model> --smoke`.

Tests: `backend/tests/test_llm.py` uses a fake transport; add policy cases for the new provider there.
