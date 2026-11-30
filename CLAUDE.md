# CLAUDE.md: conventions for building FinDoc

The spec is `docs/architecture.md`. Build milestone by milestone (section 20); stop for review after each.

## Hard rules
- **Money is integer paise.** Never floats for amounts. Convert at the edges only.
- **Never call a model outside `backend/adapters/llm`.** All AI goes through the router and its data-policy guard.
- **The LLM reads; code checks.** Maths, GST rates, totals and duplicate checks are plain Python in `backend/core/rules`.
- **Real data never reaches a `free_hosted` provider.** `is_synthetic=false` + `free_hosted` is refused before sending.
- **No PII in prompts or logs.** Mask first; real values only in the encrypted `pii_vault`.
- **`backend/core/` is pure logic:** no FastAPI, SQLAlchemy, filesystem or network imports. Adapters live in `backend/adapters/`.
- **No hard-coded model names, keys or limits:** read them from `backend/config.py` (`Settings`).
- **Server binds 127.0.0.1** unless auth is on.
- **Tests are required** for every change; rules need before/after-effective-date tests.
- Only synthetic bills in the repo, samples, tests and screenshots. Never commit a real bill.
- Schema changes go through a new Alembic migration in `backend/adapters/db/migrations/versions/`.

## Frontend
- All colours, fonts, radii and spacing come from `frontend/src/theme.css` tokens. Never hard-code a colour in a component.
- Status = words + colour, never colour alone. Real `<button>`/`<a>`, visible focus rings, 44 px touch targets.
- Money shown with ₹ and two decimals. Every screen has an empty state.

## Commands
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format .`, `uv run mypy`
- `cd frontend && npm run build` (output served by FastAPI from `frontend/dist`)
- `uv run python -m evals.generator all` rebuilds `samples/` and the golden set (deterministic)
- `uv run findoc` runs the app on http://127.0.0.1:8000
