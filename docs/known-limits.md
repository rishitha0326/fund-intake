# Known limits

Every limit we know about as of Part 15 (2026-12-06). Each line says what happens and, where it helps, where the rule lives.

## Test data
- The starter app and the real sample PDFs were not available. Every test document is generated, and the funds, investors and holdings in `backend/seed.py` are placeholders. Documents for other funds or investors classify and extract, but end in `needs_review` with `fund_unmatched` or `investor_unmatched` until those records exist. There is no roster import yet: add them to `seed.py` (the lists at the top) and run `python seed.py`.
- No demo investor named John Doe is seeded, so the brief's example question needs his documents uploaded and approved first.

## Documents
- New documents are extracted live by Claude Sonnet when `ANTHROPIC_API_KEY` is set (`EXTRACTION_CLIENT_MODE=auto`, the default). Without a key, extraction only replays recorded cassettes, so only the four goldens extract.
- Only three document types are imported: capital call notices, distribution notices and capital account statements. Anything else (K-1s, subscription agreements, side letters, brokerage statements, letters) is rejected with an `unsupported_document` alert.
- Classification below 0.8 confidence (`CLASSIFICATION_THRESHOLD`) goes to review instead of being imported.
- Scanned pages are not OCR'd. If no page has a text layer, the whole PDF goes to Claude as a document block. A mixed PDF sends only the pages that have text, so a scanned page inside a text PDF is not read.
- Classification reads only the first two pages, at most 6,000 characters.
- Uploads are limited to 25 MB. Exact duplicates (same SHA-256) are rejected. A re-scan of the same paper is a different file and is not caught.
- Fees and return of capital are always stored as positive amounts. A document that shows a refund of a fee as a separate credit would be recorded as a fee.

## Validation and matching
- Fund names match exactly or by fuzzy `token_set_ratio` of at least 92 (`FUND_FUZZY_THRESHOLD`). `token_set_ratio` scores a subset as 100, so a document naming only "Granite" would match "Granite Peak III" if no other fund is close.
- Investor names match exactly, by account number, or by fuzzy `token_sort_ratio` of at least 90 (`INVESTOR_FUZZY_THRESHOLD`).
- A leader less than 3 points ahead of the runner-up (`MATCH_TIE_MARGIN`) is ambiguous and never auto-resolves.
- `investors.name` is unique, so two different investors with the same legal name cannot both exist.
- Field confidence below 0.85 (`FIELD_CONFIDENCE_THRESHOLD`) gives a warning only. It does not block posting.
- Rounds are keyed by fund, type and number. A notice with no round number cannot be matched to a round and needs a manual override.

## Money and totals
- Amounts are integer cents. Currencies are never converted.
- A holding's currency is its fund's `commitment_currency`. A fund is assumed to report in one currency, so fund and holding totals are single-currency. Firm and investor totals are kept per currency and never summed across currencies.
- "Called capital" excludes fees (docs/metrics.md). "Money called" in the review screen includes them.
- Return of capital larger than distributions is reported as is with a flag, never clamped.

## Review and posting
- Posted rows are immutable. There is no reversal or adjustment flow yet; a wrong posted row cannot be corrected through the app.
- A document with posted, rejected or edited rows cannot be reprocessed.
- There is no login. `X-Reviewer` is a name the user types; anyone who can reach the API can claim any name. The app is meant to run on one machine.

## Pipeline and operations
- Background work runs in FastAPI BackgroundTasks inside the server process. A restart loses running work. At startup, documents unfinished for more than 10 minutes are marked `needs_review` with a `pipeline_interrupted` alert. A document interrupted less than 10 minutes before a restart is not marked until the next start after it is 10 minutes old; `scripts/find_stuck.py` lists them.
- With more than one server process, a document another process is still working on could be marked interrupted. Run one process.
- Each model call has a 60-second timeout (`MODEL_TIMEOUT_SECONDS`) and one retry after 2 seconds on connection errors, timeouts, 429 and 5xx.
- SQLite only. Backups use the SQLite backup API (`scripts/backup.py`).
- An upload sent without a Content-Length header (chunked) is spooled to a temporary file by the server before the size check; the handler still reads at most 25 MB of it.

## Search and chat
- Search is keyword only (SQLite FTS5, BM25). It misses paraphrases ("payout" does not find "distribution"), has no stemming ("distributions" does not find "distribution"), finds nothing for typos, and does not search amounts reliably. See docs/retrieval.md.
- Chat amounts come only from SQL tool results. Any amount it cannot ground triggers one repair; a second failure shows the answer with a "could not be verified" note.
- Chat sends the last 10 turns of history, allows at most 6 tool rounds per question, 2,000 characters per message and 100 turns per session.
- "Past week" and "past month" are not understood as date ranges.
- There is no endpoint that lists chat sessions, so the chat page shows only sessions opened in the current browser tab plus the last one used.

## Cost reporting
- Costs are estimates from prices in config, checked 2026-12-06. Haiku 5.5 prompts over 100,000 tokens cost 5 times more; classification never sends that much, so the higher tier is not modeled.
- Calls served from cassettes are counted separately (`replayed_calls`) because they cost nothing to run.
