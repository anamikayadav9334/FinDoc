# Privacy

FinDoc runs on your computer. It sends nothing home: no telemetry, no accounts.

**What is stored:** everything lives in `./findoc-data/`: `findoc.db` (bills, checks, settings, encrypted personal-data vault), `files/` (originals, auto-deleted after 90 days by default), `cache/`, `logs/` (masked text and ids only), `exports/`. Delete the folder to remove everything.

**What may leave your computer, by mode**

| Mode | What leaves |
| --- | --- |
| Demo | Only the bundled fake bills, sent to the AI provider you configure |
| Private real | Nothing |
| Real + paid API | Masked bill text (names, phones, emails, addresses, UPI, PAN replaced by placeholders) sent to your paid provider; for very unclear scans, the image with personal details blacked out |

Real bills are never sent to a free-tier AI key; the app refuses before sending.

**AI calls:** every call passes a data-policy guard first. Real bills never go to a free-tier key; a hosted key counts as paid only after you confirm it in Settings; Private mode uses local models only; masked text is re-checked for personal details right before sending. The AI library is set to use its bundled price list, so it does not contact the internet on its own.

**One-time model download (native install only):** on first use FinDoc downloads an English OCR model (about 9 MB) from Hugging Face and GitHub, pinned and checksum-verified. No bill data is sent. The Docker image already contains it. Set `OCR_MODEL_DOWNLOAD=false` to skip it.

**Raw readings and the vault:** the text read from each page and the real values behind placeholders like `[PHONE_1]` are stored encrypted (AES-256-GCM) in `findoc.db`, with a key in `findoc-data/vault.key` readable only by you. They are deleted with the bill. Only masked text is ever sent to an AI model; if masking leaves a known personal value behind, the bill is stopped instead.

**What is masked:** customer names, phone numbers, emails, street addresses (including the seller's), UPI IDs, PAN, Aadhaar and card numbers. GSTINs and business names are kept because the checks need them.

**Logs** (`findoc-data/logs/`, kept 14 days) hold bill ids, never bill text; phone numbers, emails, UPI IDs and card numbers are scrubbed from every line as a safety net.

**PIN lock (optional):** with a PIN, the encryption key is itself locked by a key derived from your PIN (Argon2id); the plain key file is removed, so a stolen laptop can't decrypt personal details. FinDoc locks after 15 minutes idle and wipes the key from memory; wrong PINs are slowed down. Forgetting the PIN means the encrypted data can't be recovered.

**Deleting:** original files are auto-deleted after 90 days (or right after you confirm a bill). *Delete everything* in Settings removes every bill, file, result, cache entry, log and backup, compacts the database and switches to a new encryption key.

**Backups:** a copy of the database is kept for each of the last 7 days in `findoc-data/backups/` (personal details inside stay encrypted).

API keys live only in `.env` or a key file readable only by you, never in the database, logs or Git.
