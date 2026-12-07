# Validation rules (Part 6)

Deterministic checks that run on every successful extraction (`backend/validation.py`, rules in `backend/rules/`). No rule calls a model. Each finding becomes one alert whose type is the rule code. Any error sends the document to `needs_review`; warnings alone leave it in `processing` (ready for matching).

Keep this table in sync with the `CODES` dicts in `backend/rules/*.py`. `tests/test_validation_report.py` fails when they differ.

| Code | Severity | Document type | Check |
|---|---|---|---|
| `missing_required_field` | error | all | fund_name, investor_name, account_number, currency, or a date or money field of the type is null or absent. |
| `low_confidence_field` | warning | all | A non-null field (or line item amount) has confidence below `FIELD_CONFIDENCE_THRESHOLD` (default 0.85). |
| `invalid_currency` | error | all | currency is not three uppercase letters. |
| `negative_amount` | error | all | A money field or line item amount is below zero; fees and return of capital are stored as positive numbers. A negative `other` line item is a deduction (such as withholding) and is not flagged. |
| `amount_precision` | error | all | A money value is not a whole number of cents (more than 2 decimal places, or not a number). |
| `future_date` | error | all | notice_date or as_of_date is after `TODAY_OVERRIDE` or today's date (today passes); due and payment dates may be in the future. |
| `unparseable_date` | error | all | A date is not an ISO `YYYY-MM-DD` string or date. |
| `page_out_of_range` | warning | all | A field's or line item's cited page is not between 1 and the document's page count. |
| `due_before_notice` | error | capital_call | due_date is before notice_date. |
| `call_total_mismatch` | error | capital_call | total_called_amount equals neither the sum of `capital_call` line items nor that sum plus the fee line items (notices may state either); other items never count. |
| `no_call_line_items` | warning | capital_call | There are no `capital_call` line items, so `call_total_mismatch` is skipped. |
| `commitment_exceeded` | warning | capital_call | total_called_amount is greater than commitment_amount. |
| `zero_call` | warning | capital_call | total_called_amount is zero. |
| `payment_before_notice` | error | distribution | payment_date is before notice_date. |
| `net_mismatch` | error | distribution | net_distribution_amount does not equal gross_distribution_amount minus the fee line items and minus any negative `other` line items such as withholding (net must equal gross when there are none). |
| `return_of_capital_exceeds_gross` | error | distribution | return_of_capital_amount is greater than gross_distribution_amount. |
| `return_of_capital_mismatch` | warning | distribution | return_of_capital_amount does not equal the sum of `return_of_capital` line items, when such items exist. |
| `contributions_exceed_commitment` | warning | capital_account_statement | contributions_to_date is greater than commitment_amount. |
| `distributions_exceed_contributions` | warning | capital_account_statement | distributions_to_date is greater than contributions_to_date (possible in real funds). |
| `ending_capital_negative` | error | capital_account_statement | Not a separate rule: a negative ending_capital_amount is reported by `negative_amount`. |

## Notes

- Checks that compare two values are skipped when either value is missing or invalid; the missing or invalid value is already reported by a shared check.
- A rerun (`POST /documents/{id}/validate`) resolves the document's open alerts whose type is a validation code before writing new ones.
- An open classification or extraction alert keeps the document in `needs_review` even when validation is clean.

## Golden fixtures

`cd backend && python scripts/validate_goldens.py` (replayed cassettes, prompt 2026-12-06.2, today 2026-12-06): all four goldens have 0 errors and 0 warnings. Never edit a golden file to make it pass; fix the rule, the fixture or the prompt, and say which.

History: the first Part 6 run found three disagreements, each fixed at its cause.
- `call_total_mismatch` counted only `capital_call` lines, but notices state a total due that includes fees (granite 106,250, cedar 48,500). The rule now accepts either total.
- `future_date` checked due dates, which are normally in the future. It now checks notice_date and as_of_date only. The Cedar fixture was also future-dated; its dates moved to 20 November / 11 December 2026.
- The extraction prompt recorded a fee shown as "($1,250.00)" as -1250.00, against the positive-amounts rule. The prompt now says fees and return of capital are positive (version 2026-12-06.2), and the distribution golden expects 1250.00.
