# Changelog

All notable changes. Versions follow [semantic versioning](https://semver.org/). Rule files carry their own versions (`rules/*.yaml`), so a GST change can ship as a rules-only release.

## v0.1.0 — first release

**Reading and checking**
- Upload PDFs, scans, phone photos and screenshots (Demo mode: the 20 fake sample bills).
- Exact text from PDFs; OCR (RapidOCR, English model) with paper crop, deskew and contrast for photos.
- Classifies food-delivery bills and GST invoices; the AI extracts fields from **masked** text, code checks everything.
- 16 dated GST and fee checks: GST rates by bill date, delivery-fee GST from 22 Sep 2025, GST added twice, totals, discounts, CGST/SGST vs IGST, GSTIN check digit, line maths, duplicates and possible duplicates, outliers, rate changes.
- Review screen with the source of each field highlighted on the bill; fix, confirm, bulk confirm.
- When the AI can't read a bill, the form is **pre-filled by plain rules** from the bill text (each value marked "Check"), never confirmed on its own.
- Amounts in real-world formats (`₹1,234.50`, `Rs. 99/-`, `1,23,456`, `(50.00)`, 1 or 3+ decimals) parsed with integer paise maths, no floats; bills in another currency are flagged.

**Reports and questions**
- Monthly summary, fees, GST by month and vendor, top vendors, issues; Excel, PDF and CA-pack exports.
- Ask FinDoc: plain-English questions answered with guarded, read-only SQL; numbers come from your data.

**Privacy and safety**
- Three modes (Demo, Private real, Real + paid API); real bills never go to a free AI tier.
- Names, phones, emails, addresses, UPI, PAN, Aadhaar masked before any AI call; real values encrypted (AES-256-GCM).
- Optional PIN (Argon2id) that locks the encryption key; auto-lock after 15 minutes.
- Auto-delete of originals, daily backups, delete everything, export all. No telemetry.
- API keys are scrubbed from every log line; HTTP client request logging is silenced.
- Name masking tolerates OCR misreads of labels ("Dolivered to", "Cust0mer").
- Private mode can use a small local model on 8 GB machines (`LLM_PRIVATE_MODEL=ollama/phi3`); the status page says when Ollama is off or a model isn't downloaded.

**Quality**
- Synthetic bill generator and a 300-bill labelled golden set; eval results published in the README; CI smoke eval on every pull request.

Known limits: English bills only; one bill per file; GST rule values not yet confirmed by a CA.
