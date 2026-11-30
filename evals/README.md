# Evals and synthetic data

All bills here are **fake**: names, phones, emails, addresses, GSTINs and businesses are invented. The platform names (QuickBite, TastyGo) are fictional look-alikes of common layouts, not real branding.

## Build

```bash
uv run python -m evals.generator golden    # 300 bills -> evals/golden/synthetic/ (not in Git; ~15 s, ~17 MB)
uv run python -m evals.generator samples   # 20 bills  -> samples/ (shipped in the repo)
uv run python -m evals.generator all
```

The same seed always gives the same bills, labels and files.

## Output

```
<set>/manifest.json         # bills in UPLOAD ORDER (duplicate and history checks depend on it)
<set>/files/<id>.pdf|.jpg   # pdf_text (text layer), pdf_image (scan, no text), photo (phone-style JPEG)
<set>/labels/<id>.json      # ground truth
```

Each label has:

| Key | Meaning |
| --- | --- |
| `fields` | Values **as printed** (FoodBill / GstInvoice schema, money in paise), i.e. the extraction ground truth, even where the bill is wrong |
| `errors` | Injected error (at most one per bill) |
| `expected_checks` | `rule_id -> pass / warn / fail` for every rule of that bill type |
| `duplicate_of` | Id of the original for `duplicate` / `near_duplicate` copies |
| `pii` | Personal values printed on the bill; masking must remove every one |
| `render`, `render_params` | How the file was produced (blur, tilt, shadow ... for photos) |
| `smoke` | Part of the 40-bill CI smoke subset |

## Injected errors

| Bill type | Error | Expected result |
| --- | --- | --- |
| Food | `wrong_gst_rate` (food GST at 12/18% while printed as 5%) | `food_gst` fail |
| Food | `gst_twice` (platform fee "incl. GST" plus a separate GST line) | `platform_fee_gst` fail |
| Food | `bad_total` | `total_math` fail |
| Food | `missing_discount` (coupon shown, not subtracted) | `discount_applied` + `total_math` fail |
| Food | `invalid_gstin` | `gstin_format` fail |
| Food | `delivery_gst_early` (18% GST on delivery fee before 22 Sep 2025) | `delivery_fee_gst` fail |
| Food | `duplicate` (same platform + order id) | `duplicate` fail |
| GST | `wrong_gst_rate`, `bad_total` | `tax_math` fail |
| GST | `invalid_gstin` | `gstin_format` fail |
| GST | `tax_split` (IGST on intra-state or CGST/SGST on inter-state) | `tax_split` fail |
| GST | `line_math` (qty x rate != amount) | `line_math` fail |
| GST | `missing_field` (no invoice number) | `required_fields` fail |
| GST | `duplicate` (same seller GSTIN + invoice no) | `duplicate` fail |
| GST | `near_duplicate` (same seller + total within 7 days, new invoice no) | `duplicate` warn |
| GST | `outlier` (8x the vendor's usual amount) | `outlier` warn |
| GST | `rate_history` (item's GST rate differs from vendor's earlier bills) | `rate_history` warn |

Food bills with surge, rain, small-order or late-night fees expect `extra_charges` = warn (a flag, never an error).

## Conventions the rules engine must share

- Food: `total = item_total + packaging + delivery_fee + delivery_fee_gst + platform_fee + platform_fee_gst + extras + food_gst - discount`; food GST is on `item_total + packaging`, printed as CGST + SGST halves.
- Delivery-fee GST is 18% for bills dated on or after 2025-09-22, none before. Both boundary dates are in the golden set.
- Money tolerance is ₹1. `outlier` = total above 3x the median of the vendor's 3+ earlier bills. `rate_history` = rate differs from the item's most common earlier rate at that vendor. Duplicates are counted once in history.
- If the buyer GSTIN is missing, the home state (`29`, Karnataka) is used for `tax_split`.
- Clean invoices use only the 5% and 18% slabs, which exist on both sides of the Sep 2025 rate change.

`evals/tests/test_generator.py` re-derives every expected check from the printed fields with an independent oracle, so the labels are verified, not assumed.
