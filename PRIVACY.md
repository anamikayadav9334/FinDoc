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

API keys live only in `.env` or a key file readable only by you, never in the database, logs or Git.
