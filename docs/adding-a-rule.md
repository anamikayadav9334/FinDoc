# Adding or changing a rule

All money checks are plain Python driven by dated YAML files in `rules/`. A bill is checked against the rule versions **in force on its bill date**, not today's.

## Change a rate (most GST changes)

Rates live in the rule's `params`. Never edit an old version in place: end it and add a new one, so older bills keep their old rate.

```yaml
- id: delivery_fee_gst
  version: 1
  effective_from: 2017-07-01
  effective_to: 2025-09-21      # end the old version the day before
  params: {rate: 0}
- id: delivery_fee_gst
  version: 2
  effective_from: 2025-09-22
  params: {rate: 18}
  source: https://cbic-gst.gov.in/...   # link the official notification
  verified_by_ca: false                 # set true once a CA has confirmed it
```

Versions of one rule may not overlap; FinDoc refuses to start (startup check "rules") if they do. Bump `file_version` at the top of the file so results record which rules were used.

## Add a new check

1. Add the definition to `rules/<doc_type>.yaml` (id, version, dates, params).
2. Write the check in `backend/core/rules/food.py` or `gst.py`:

   ```python
   @check(DT, "my_rule")
   def my_rule(b: FoodBill, rule: RuleDef, ctx: Context) -> CheckResult:
       ...
       return result(rule, "fail", f"... {PLEASE_CHECK}", expected, actual)
   ```

   Return `pass`, `warn` or `fail` with a plain sentence. Say "possible error, please check", never "fraud". Money is integer paise; use `ctx.tolerance` (₹1) for rounding.
3. Tests in `backend/tests/test_rules.py`: a passing and a failing bill, and for dated rules a bill on the day before and the day of each `effective_from`.
4. If the generator should inject this error, add it to `evals/generator/build.py` (`ERROR_EFFECTS`, `apply_*_error`) and the oracle in `evals/tests/test_generator.py`.
5. Run `uv run pytest` and `uv run python -m evals.run_evals --smoke`.

FinDoc is a checking tool, not tax advice: confirm rule values with a CA before a release.
