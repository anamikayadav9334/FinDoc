# FinDoc

**Status: early development (milestone M5). Bills are added, safety-checked, read and masked; the AI layer (router, data-policy guard, cache, cost log) is ready, but fields are not yet extracted or verified.**

FinDoc is a free, open-source app that runs entirely on your own computer. It reads food-delivery bills and GST invoices, checks every amount, GST rate and fee, and turns them into clean reports. No servers, no shared database, no telemetry.

> FinDoc is a checking tool, not tax advice.

## Three modes

| Mode | Data | AI | Where data goes |
| --- | --- | --- | --- |
| Demo (default) | Included fake bills only | Free API key or local model | Fake data only |
| Private real | Your real bills | Local models (Ollama), ~16 GB RAM | Nothing leaves your computer |
| Real + paid API | Your real bills | Your own paid API key | Masked text to your paid provider |

- Trying it out? Use Demo mode with the included fake bills and a free API key.
- Using real bills? Use a local model (free, fully private) or a paid API key.
- **Never use real bills with a free API key.** Free tiers may use your data to improve their products.

## Quick start (Docker)

```bash
git clone <this repo> findoc && cd findoc
cp .env.example .env          # paste a free API key for Demo mode
docker compose up             # add --profile local-ai to also run Ollama
```

Open http://localhost:8000.

On macOS, install Ollama natively instead of the `local-ai` profile (Docker can't use the Apple GPU) and set `OLLAMA_URL=http://host.docker.internal:11434`.

## Native install (no Docker)

```bash
uv sync
(cd frontend && npm ci && npm run build)
uv run findoc
```

## Your data

Everything you own lives in `./findoc-data/` (database, files, cache, logs, exports). Delete that folder to remove everything. See [PRIVACY.md](PRIVACY.md).

## Development

```bash
uv sync                               # backend deps
uv run pytest                         # tests
uv run ruff check . && uv run mypy    # lint + types
cd frontend && npm ci && npm run dev  # UI on :5173, proxies /api to :8000
uv run python -m evals.generator all  # build fake sample + golden bills
```

`samples/` holds 20 fake bills for the demo. See [evals/README.md](evals/README.md).

The full design is in [docs/architecture.md](docs/architecture.md). Build conventions are in [CLAUDE.md](CLAUDE.md).

## Eval results

Published here from milestone M11.

## Licence

MIT. See [LICENSE](LICENSE).
