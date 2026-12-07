# Fund Transaction Intake: one-page writeup

## What it does
An advisor uploads a private fund PDF: a capital call notice, a distribution notice or a capital account statement. The system reads it, checks the numbers, works out which investor and fund it belongs to, and prepares draft ledger entries. A staff member reviews each draft against the PDF and approves or rejects it. The dashboard and the chat assistant only count approved entries.

## Approach
The model extracts and code decides. Claude Haiku classifies the document. Claude Sonnet copies each field with its page number and a short quote, and never does arithmetic. Code then checks totals, dates and required fields, and matches the fund, investor, holding and round with fixed rules. Anything uncertain gets an alert. Nothing reaches the ledger without a named reviewer's approval, and posted rows cannot be changed through the API.

## Key decisions
- **Integer cents.** Every amount is stored as whole cents, so totals never drift from rounding.
- **Drafts before posting.** The pipeline only writes drafts. A reviewer's approval is the only way a row is posted, so a bad extraction costs a review, not a wrong balance.
- **Keyword search before embeddings.** SQLite full-text search needs no extra service and gives repeatable results. The chat eval tells us whether it is enough.
- **Chat figures come from SQL, quotes from documents.** Every amount in a chat answer must equal a value returned by a database query in that turn. Document text can be quoted and cited, but it never supplies a number. This also blocks instructions hidden in a PDF.

## Results
The starter app and the real sample PDFs were not available, so every document used in testing was generated (reportlab), and the funds, investors and holdings in `seed.py` are placeholders. Test set: four synthetic golden PDFs (two capital calls, one distribution, one statement), and 24 chat questions on a fixture database, three of them with instructions planted in a document page. All runs were on 2026-12-06.

Replayed (recorded responses, no API calls; Step 5, clean copy of the repository):
- Unit and API tests: 465 passed, 0 failed, 5 skipped (the live tests). Browser tests: 13 passed. Frontend tests: 28 passed.
- Extraction: 100% of money fields, dates and text fields on all four goldens; all four validate with 0 errors.
- Chat: 24 of 24 scored, 100% on behavior, grounding, amounts and documents.

Live (real API; Step 6):
- Live classifier tests: 4 passed. Each golden classified correctly at confidence 0.96 to 0.97.
- Extraction recording: 100% of money fields, dates and text fields on all four goldens.
- Chat eval: 24 of 24, 100% on all four scores; one answer needed the repair step and passed it.

- New documents are extracted live: with `ANTHROPIC_API_KEY` set, extraction calls Claude Sonnet directly (cassettes are only for tests). A never-seen distribution notice with a different layout (day-month dates, "USD" amounts, a withholding line in parentheses) went from upload to drafts in one live run: classified at 0.97, every field correct, two correct drafts (gross 60,000.00 and return of capital 18,700.00), $0.018. It exposed one general gap, now fixed: a withholding deduction was flagged as a negative amount and broke the net check; negative "other" rows now count as deductions.

Security review: 9 items checked. One failed and was fixed: 8 write endpoints did not require a reviewer name.

## Cost
From the live runs, priced with the rates in config (checked 2026-12-06):
- Classification: 6,114 input and 554 output tokens for 4 documents, $0.0009 in total, about $0.0002 per document.
- Extraction: 13,811 input and 3,340 output tokens for 4 documents, $0.0610 in total, about $0.015 per document.
- So one document costs about $0.016 to process, almost all of it extraction.
- Chat: 58 model calls for 24 questions, $0.1401 in total, about $0.006 per question.

The app now records these numbers for every upload and chat turn; `GET /usage/summary` reports them.

## What I would do next
- Test on real documents: run the firm's own sample PDFs live and fix what they show. Until then, layouts beyond the generated ones are untested.
- Add a roster import (JSON or CSV) for funds, investors and holdings, and a way to create a missing one from an unmatched alert. Today a reviewer's own funds and investors must be added to `seed.py`.
- Add embeddings if the chat eval starts showing keyword misses on paraphrased questions.
- Move background work to a real queue, so a restart does not interrupt processing.
- Add sign-in, so the reviewer name is a verified identity and not a typed one.
- Add corrections to posted rows as reversing and adjusting entries, keeping the original row.
