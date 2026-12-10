# Changelog

All notable changes. Versions follow [semantic versioning](https://semver.org/). Rule files carry their own versions (`rules/*.yaml`), so a GST change can ship as a rules-only release.

## v0.1.1 — bug fixes (10 December 2026)

**Privacy (masking)**
- A phone number after a platform name ("Swiggy: 9876543210") is now masked. Only the bracket form ("Zomato[…]") counts as an order ID.
- An address with no "Address:" label (lines ending in a PIN code, e.g. "…, Lucknow, Uttar Pradesh - 226010") is masked in full, along with the name line printed right above it. Shop names above their own address are kept.
- Landline numbers with an STD code ("0522-2345678", "(011) 23456789") are masked. Invoice numbers like "INV-0012-345678" are not touched.

**Checks**
- One misread line amount on a single-rate GST invoice is reported once (as a line problem), not twice. Tax is checked against the printed taxable value as well as the lines.

**Other**
- Auto-delete no longer removes page images that another bill from the same file still uses.
- Ask FinDoc understands "this quarter" and "last quarter".
- SECURITY.md: set a PIN before opening FinDoc to your network.

## v0.1.0 — first release (2 December 2026)

### Fixes from testing a real Zomato bill

**Checks**
- A single "Taxes" line (food GST + GST on fees) is checked as one figure: e.g. ₹17.70 = 5% on food (₹15.00) + 18% on the platform fee (₹2.70). No more false "wrong GST rate" alarms.
- "Free Delivery with Gold" and similar waivers are a delivery discount: no delivery GST is due and the total adds up.
- Restaurant slips that say GST is paid by the platform under section 9(5) are no longer flagged for missing GST.
- Donations (e.g. Feeding India) are not counted as extra charges.
- Whole-rupee amounts printed without decimals ("284") count as found, so correct bills aren't sent for review.

**Privacy (masking)**
- Delivery addresses that wrap over several lines are masked in full (before, only the line with the label was).
- "Restaurant Name:" and similar labels no longer mark a business as a person.
- A delivery partner's name is masked like the customer's.
- Order IDs shaped like phone numbers (e.g. Zomato's 10-digit IDs) are kept, so duplicates are still caught; real phone numbers are still masked.

**When the AI is down**
- Rate limits, server errors and timeouts now show **Waiting for AI** and retry automatically after 1, 5, 15, 30 and 60 minutes, then fall back to the pre-filled manual form.
- New **Try the AI again** button for bills that need manual entry (also in bulk on Bills & review).

### Everything in the first release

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
