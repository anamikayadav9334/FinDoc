# Contributing

1. Read `docs/architecture.md` and `CLAUDE.md`.
2. `uv sync`, then `uv run pytest`, `uv run ruff check .` and `uv run mypy` must pass.
3. New bill layouts are contributed as **synthetic bills only**, never real ones.
4. Rule changes must link the official notification and include tests just before and after the effective date.
