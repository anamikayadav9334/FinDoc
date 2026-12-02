# Troubleshooting

| What you see | Fix |
| --- | --- |
| Banner: "Startup checks need attention: No API key for gemini/..." | Copy `.env.example` to `.env` and set `GEMINI_API_KEY` (a free key is fine for Demo mode). Restart. |
| "Ollama isn't running" | Start Ollama (`ollama serve`) and pull the models: `ollama pull qwen2.5:7b` and `ollama pull qwen2.5vl:7b`. On macOS with Docker, run Ollama natively and set `OLLAMA_URL=http://host.docker.internal:11434`. |
| Bills show "Waiting for AI" | The AI service was busy or unreachable (rate limit, server error, timeout). FinDoc retries by itself after 1, 5, 15, 30 and 60 minutes. Settings → Test connection shows whether it's back. |
| Bills stay at "Needs manual entry" | The AI didn't answer, even after retrying. When it's back, open the bill and press **Try the AI again** (or select several in Bills & review). Free Gemini keys have per-minute and daily limits (HTTP 429): wait, or use a paid key. |
| "Uploads are off in Demo mode" | Demo mode only processes the fake samples. Switch to Private real or Real + paid in Settings. |
| "Real bills are never sent to a free AI service" | Expected in Real + paid mode until you list your provider as paid (`LLM_PROVIDER_POLICY=gemini=paid`) and tick the paid-account confirmation. |
| "Photo unclear, please check or retake" | OCR confidence was low. Retake in good light, flat, filling the frame, or type the key fields. |
| Locked and forgot the PIN | The encrypted data can't be recovered without it. Stop FinDoc and delete the `findoc-data` folder to start over. |
| "Uploads are paused: only N MB of disk space left" | Free up at least 1 GB. Old originals are auto-deleted after 90 days (Settings → Privacy). |
| Port 8000 in use | Set `FINDOC_PORT=8010` in `.env`. |
| Database problem after an update | Settings → Your data → Restore a backup (the last 7 days are kept), then restart FinDoc. |
| `uv sync` fails: "Failed to fetch … en_core_web_sm-3.8.0 … release-assets.githubusercontent.com … operation timed out", or the banner says "The English name-detection model is missing" | The masking model downloads from GitHub release files, which some networks block or which can be briefly unavailable. Retry later or on another network, or download the wheel in a browser from https://github.com/explosion/spacy-models/releases/tag/en_core_web_sm-3.8.0 and run `uv pip install ./en_core_web_sm-3.8.0-py3-none-any.whl`. The Docker image already includes it. |
| First start is slow | The English OCR model (~9 MB) downloads once on a native install. The Docker image already includes it. |

Still stuck? Open an issue with the bug template. Never attach a real bill.
