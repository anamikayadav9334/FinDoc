Set: **golden (smoke)**, 40 fake bills · model `gemini/gemini-3.1-flash-lite` · 2026-12-01

| Metric | Text PDF | Scanned PDF | Phone photo | All |
| --- | --- | --- | --- | --- |
| Reading: key values found | 100.0% | 97.8% | 95.7% | 98.0% |
| Field accuracy (extraction) | 94.1% | 97.7% | 97.8% | 96.2% |
| Median seconds per bill | 5.13 | 5.23 | 5.49 | |

| Metric | Result |
| --- | --- |
| Personal details leaked to the AI | 0 of 162 |
| Classification accuracy | 100.0% |
| Errors caught (recall) | 95.8% (23 of 24) |
| Alarm precision | 79.3% (6 false of 29) |
| Cost per bill | ₹0.00 (free tier) |
| Ask FinDoc: same rows as reference SQL | 66.7% of 12 questions |

Weakest fields: line_amounts 92.3%, line_count 92.3%, restaurant_name 95.2%, bill_date 100.0%
