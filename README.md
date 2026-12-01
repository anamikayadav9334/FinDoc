# FinDoc

**Status: early development (milestone M9). Add bills, review every check, confirm, see reports, export Excel / PDF / a CA pack, and ask questions about your confirmed bills. Setup wizard, modes and privacy controls come next.**

FinDoc is a free, open-source bill and invoice checker that runs entirely on your own computer. It reads GST invoices and bills — PDFs, scans and phone photos — verifies every amount, GST rate, GSTIN and fee, flags errors and duplicates, and turns everything into clean reports ready for filing or your CA. No servers, no shared database, no telemetry.

**Built for**

- **Individuals** who want to check what they were charged on delivery and other bills
- **Shop owners and small businesses** reconciling purchase invoices and GST input credit
- **Chartered accountants** reviewing client bills in bulk and exporting a CA pack
- **Developers** who want a private, extensible document pipeline (OCR, masking, LLM extraction, rule checks)

**Supported today:** GST tax invoices (any seller; intra- and inter-state) and food-delivery bills. More bill types can be added as layouts and rules (see `docs/`).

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
uv run python scripts/dev_fake_ai.py  # UI development: samples answered by a stand-in AI (no key)
```

`samples/` holds 20 fake bills for the demo. See [evals/README.md](evals/README.md).

The full design is in [docs/architecture.md](docs/architecture.md). Build conventions are in [CLAUDE.md](CLAUDE.md).

## Eval results

Published here from milestone M11.

## Licence

MIT. See [LICENSE](LICENSE).
