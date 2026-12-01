Set: **golden**, 300 fake bills · model `gemini/gemini-3.1-flash-lite` · 2026-12-01

| Metric | Text PDF | Scanned PDF | Phone photo | All |
| --- | --- | --- | --- | --- |
| Reading: key values found | 100.0% | 96.7% | 93.0% | 96.8% |
| Field accuracy (extraction) | 100.0% | 96.5% | 96.9% | 98.0% |
| Median seconds per bill | 5.13 | 5.26 | 5.38 | |

| Metric | Result |
| --- | --- |
| Personal details leaked to the AI | 0 of 1204 (re-measured after the OCR name-label fix; was 1) |
| Classification accuracy | 100.0% |
| Errors caught (recall) | 98.3% (178 of 181) |
| Alarm precision | 83.6% (35 false of 213) |
| Cost per bill | ₹0.00 (free tier) |
| Ask FinDoc: same rows as reference SQL | 66.7% of 12 questions |

Weakest fields: seller_name 89.9%, line_amounts 94.3%, line_count 95.7%, restaurant_name 96.0%
