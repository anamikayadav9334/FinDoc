# FinDoc

[![CI](https://github.com/anamikayadav9334/findoc/actions/workflows/ci.yml/badge.svg)](https://github.com/anamikayadav9334/findoc/actions/workflows/ci.yml)
[![Evals](https://github.com/anamikayadav9334/findoc/actions/workflows/evals.yml/badge.svg)](https://github.com/anamikayadav9334/findoc/actions/workflows/evals.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue.svg)](LICENSE)

FinDoc is a free, open-source bill and invoice checker that runs on your own computer. It reads GST invoices and bills (PDFs, scans and phone photos) and checks every amount, GST rate, GSTIN and fee. It flags errors and duplicates, then turns everything into clean reports ready for filing or for your CA. There are no servers, no shared database and no telemetry.

![FinDoc demo: dashboard, upload, bill review, bills list, reports and Ask FinDoc](docs/demo.gif)

**Who it's for**

- **Individuals** who want to check what they were charged on delivery and other bills.
- **Shop owners and small businesses** reconciling purchase invoices and GST input credit.
- **Chartered accountants** reviewing client bills in bulk and exporting a CA pack.
- **Developers** who want a private, extensible document pipeline (OCR, masking, LLM extraction and rule checks).

**Supported in v0.1:** GST tax invoices (any seller, intra- and inter-state) and food-delivery bills. You can add more bill types as layouts and rules (see [Extending FinDoc](#extending-findoc)).

> FinDoc is a checking tool, not tax advice.

## What it does

1. **Reads** each bill. It uses the PDF's own text where it has one, and OCR for scans and photos (it deskews and cleans them first).
2. **Hides personal details.** Names, phones, emails and addresses are masked before any AI step. The real values are kept encrypted on your computer.
3. **Extracts** the fields with an AI model: seller, GSTIN, line items, tax, fees and total.
4. **Checks** them with plain code, not AI. It confirms that totals add up, GST rates match the date, the CGST/SGST vs IGST split is right and GSTINs are valid. It also flags fees charged GST twice, missing discounts, duplicates, unusual amounts and rate changes.
5. **You review** what was found, confirm or fix it, then export Excel, PDF or a CA pack, or ask questions in plain English ("How much GST did I pay in October?").

## Three modes

| Mode | Data | AI | Where data goes |
| --- | --- | --- | --- |
| **Demo** (default) | Included fake bills only | A free API key or a local model | Fake data only |
| **Private real** | Your real bills | Local models (Ollama), about 16 GB RAM | Nothing leaves your computer |
| **Real + paid API** | Your real bills | Your own paid API key | Masked text to your paid provider |

- **Trying it out?** Use Demo mode with the included fake bills and a free API key.
- **Using real bills?** Use a local model (free and fully private) or a paid API key.
- **Never use real bills with a free API key.** Free tiers may use your data to improve their products, so FinDoc refuses to send real bills to them.

## Quick start (about 5 minutes)

You need an AI key for Demo mode. A free [Google AI Studio](https://aistudio.google.com/apikey) key works, and so does any provider LiteLLM supports. Without a key you can still use Private mode with [Ollama](https://ollama.com).

### Option A: Docker

```bash
git clone https://github.com/anamikayadav9334/findoc.git && cd findoc
cp .env.example .env     # then open .env and paste your key after GEMINI_API_KEY=
docker compose up        # add --profile local-ai to also run Ollama
```

Or use the prebuilt image:

```bash
docker run --rm -p 127.0.0.1:8000:8000 --env-file .env -v "$PWD/findoc-data:/data" ghcr.io/anamikayadav9334/findoc:latest
```

### Option B: Native (macOS, Linux, Windows with WSL)

You need [uv](https://docs.astral.sh/uv/) and Node 20 or later.

```bash
git clone https://github.com/anamikayadav9334/findoc.git && cd findoc
cp .env.example .env     # paste your key after GEMINI_API_KEY=
uv sync
(cd frontend && npm ci && npm run build)
uv run findoc
```

Open **http://127.0.0.1:8000**. The setup wizard checks your computer and recommends a mode, tests the AI connection and offers an optional PIN. Then open **Upload bills → Sample bills → Process all 20** to see fake bills checked.

On macOS, install Ollama natively rather than using the `local-ai` profile, because Docker can't use the Apple GPU. Then set `OLLAMA_URL=http://host.docker.internal:11434`.

Having trouble? See [docs/troubleshooting.md](docs/troubleshooting.md).

## Screenshots

| | |
| --- | --- |
| ![Dashboard](docs/screenshots/10-dashboard.png) | ![Bill review](docs/screenshots/12-bill-review.png) |
| Dashboard: what needs your attention | Bill review: the original next to every check |
| ![Reports](docs/screenshots/14-reports.png) | ![Ask FinDoc](docs/screenshots/15-ask.png) |
| Reports and exports (Excel, PDF, CA pack) | Ask FinDoc: plain-English questions, shown with the SQL used |
| ![Setup](docs/screenshots/02-setup-mode-paid-confirm.png) | ![Settings](docs/screenshots/05-settings.png) |
| Setup: choose a privacy mode | Settings: mode, PIN, retention, backups, delete everything |

All screenshots use fake sample bills.

## Accuracy

FinDoc is measured on 300 synthetic bills: text PDFs, scanned PDFs and phone-style photos with blur, tilt and shadow. Known errors are planted in them. The numbers below come from `evals/run_evals.py` with the default Demo model (`gemini/gemini-3.1-flash-lite`).

| Metric | Text PDF | Scanned PDF | Phone photo | All |
| --- | --- | --- | --- | --- |
| Reading: key values found | 100.0% | 96.7% | 93.0% | 96.8% |
| Field accuracy (extraction) | 100.0% | 96.5% | 96.9% | **98.0%** |
| Median seconds per bill | 5.1 | 5.3 | 5.4 | |

| Metric | Result |
| --- | --- |
| Errors caught (recall) | **98.3%** (178 of 181 planted errors) |
| Alarm precision | 83.6% (35 false alarms of 213) |
| Bill type recognised | 100% |
| Personal details sent to the AI | **0 of 1,204** |
| Ask FinDoc: same rows as reference SQL | 66.7% of 12 questions |
| Cost | ₹0.00 per bill (free tier, fake bills only) |

Every flag is worded as "possible error, please check", because a misread amount can cause a false alarm. Ask FinDoc is the weakest area and is shown with its SQL so you can verify answers.

Every pull request runs a 40-bill smoke eval in CI. The full set runs nightly and fails if a headline number drops by more than 2 points. Full reports: [evals/results/](evals/results/).

## Your data

Everything lives in `./findoc-data/`: database, files, cache, logs, backups and exports.

- Personal details and page text are encrypted with AES-256-GCM. With a PIN, the key is wrapped with Argon2id and FinDoc locks after 15 minutes idle.
- Original files are auto-deleted after 90 days (you can change this). A backup is made each day, and the last 7 are kept.
- **Settings → Delete everything** wipes it all and rotates the key. Deleting the folder works too.

See [PRIVACY.md](PRIVACY.md) and [SECURITY.md](SECURITY.md).

## Limitations

- English bills only, one bill per file.
- Two bill types in v0.1 (GST invoices and food-delivery bills).
- The rules follow published GST rates and the September 2025 changes, but **a CA has not verified them**. Treat a flag as "please check", not as a finding.
- Accuracy is measured on synthetic bills. Real bills vary more, so review anything marked *needs review*.
- Handwritten bills and very low-quality photos are not reliably read.

## Extending FinDoc

- [Adding a rule](docs/adding-a-rule.md): dated YAML rules with before and after tests.
- [Adding a bill type](docs/adding-a-bill-type.md): schema, prompt, rules and samples.
- [Adding an AI provider](docs/adding-a-provider.md): any LiteLLM model, with its data policy.
- The full design is in [docs/architecture.md](docs/architecture.md). Build conventions are in [CLAUDE.md](CLAUDE.md).

## Development

```bash
uv sync                                       # backend deps
uv run pytest                                 # tests
uv run ruff check . && uv run mypy            # lint and types
cd frontend && npm ci && npm run dev          # UI on :5173, proxies /api to :8000
uv run python -m evals.generator all          # rebuild fake samples and the 300-bill golden set
uv run python -m evals.run_evals --smoke      # 40-bill eval (needs an AI key)
uv run python -m evals.run_evals --no-ai      # reading + masking only, no key needed
uv run python scripts/dev_fake_ai.py          # UI work with a stand-in AI (no key)
```

`samples/` holds the 20 fake bills for Demo mode. See [evals/README.md](evals/README.md) and [CHANGELOG.md](CHANGELOG.md).

Contributions are welcome. Please use the issue templates for bugs, new bill layouts and rule changes. Never attach a real bill; use the generator or redact it first.

## Licence

MIT. See [LICENSE](LICENSE). The bundled Inter font is under the SIL Open Font Licence.
