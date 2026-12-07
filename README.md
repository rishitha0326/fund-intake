# Fund Transaction Intake

Advisors upload private fund PDFs (capital call notices, distribution notices and capital account statements), and the app reads them, checks the figures and matches each one to an investor's holding. Every extracted transaction waits as a draft until a named reviewer approves it, and only approved rows count in the dashboard. A chat assistant answers questions about the records, with figures taken from the database and citations to the source page.

## Pipeline

Each upload runs these steps in the background (backend/pipeline.py):

1. **Store**: the PDF is saved under its SHA-256 hash; exact duplicates are rejected.
2. **Extract text**: page text with pdfplumber, pypdf as a fallback. No OCR.
3. **Classify**: Claude Haiku 5.5 picks one of the three supported types or rejects the file.
4. **Extract fields**: Claude Sonnet 5.5 copies the fields, with page and quote for each.
5. **Validate**: code checks totals, dates and required fields (docs/validation_rules.md).
6. **Match**: code matches fund, investor, holding and round (backend/matching/).
7. **Index**: page text goes into the keyword search index.
8. **Create drafts**: draft transactions or a draft statement.
9. **Review**: a person approves or rejects each draft; approved rows are posted.

## Setup

```bash
git clone <repo-url> fund-intake && cd fund-intake
```

```bash
cd backend && python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env    # then put your key in ANTHROPIC_API_KEY
```

```bash
alembic upgrade head    # the server also runs this on startup
```

```bash
python seed.py          # sample funds, investors and holdings
```

```bash
unset ANTHROPIC_API_KEY && uvicorn main:app --reload    # http://127.0.0.1:8000
```

In a second terminal:

```bash
cd frontend && npm install && npm run dev    # http://127.0.0.1:5173
```

A shell `ANTHROPIC_API_KEY` overrides backend/.env, so unset it first.

## Commands

All backend commands run from `backend/` with the venv active.

| What | Command |
|---|---|
| Backend unit and API tests | `pytest ../tests -q` |
| Frontend unit tests | `cd frontend && npm test` |
| End-to-end tests (own servers on 8001 and 5174) | `pytest ../tests/e2e -q` |
| Live tests (real API, costs a few cents) | `RUN_LIVE=1 pytest ../tests -m live -q` |
| Extraction replay eval | `pytest ../tests/test_eval_replay.py -q -s` |
| Golden validation check | `python scripts/validate_goldens.py` |
| Chat replay eval | `python ../tests/chat_eval/run_eval.py` |
| Record extraction cassettes (costs money) | `RECORD_CASSETTES=1 python scripts/record_cassettes.py` |
| Record chat eval cassettes (costs money) | `RECORD_CASSETTES=1 python ../tests/chat_eval/run_eval.py --live` |
| Back up database and PDFs to `backups/<timestamp>/` | `python scripts/backup.py` |
| Restore a backup (refuses an existing database without `--force`) | `python scripts/restore.py ../backups/<timestamp> --db app.db --storage ./storage` |
| List documents stuck mid-pipeline (read only) | `python scripts/find_stuck.py` |
| Check every write endpoint needs X-Reviewer | `python scripts/check_write_endpoints.py` |
| Rebuild the search index | `python scripts/reindex_all.py` |

Usage and cost: `GET /usage/pipeline?since=YYYY-MM-DD`, `GET /chat/usage?since=`, `GET /usage/summary?since=`.

## Environment variables

Set in `backend/.env` (backend) or the shell.

| Name | Required | Default | What it does |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | Required for classification and chat | none | Claude API key. Never commit it. |
| `DATABASE_URL` | Optional | `sqlite:///./app.db` | Database (SQLite only). |
| `STORAGE_DIR` | Optional | `./storage` | Where uploaded PDFs are stored by hash. |
| `CLASSIFICATION_THRESHOLD` | Optional | `0.8` | Below this classification confidence a document goes to review. |
| `EXTRACTION_MODEL` | Optional | `claude-sonnet-5-5` | Field extraction model. |
| `EXTRACTION_CLIENT_MODE` | Optional | `auto` | `auto` calls the API live when `ANTHROPIC_API_KEY` is set and replays cassettes otherwise; `live` always calls the API; `replay` serves cassettes only; `record` calls the API and writes cassettes. |
| `CASSETTE_DIR` | Optional | `tests/cassettes` | Extraction cassettes. |
| `FIELD_CONFIDENCE_THRESHOLD` | Optional | `0.85` | Below this a field gets a low-confidence warning. |
| `TODAY_OVERRIDE` | Optional | none | ISO date used as "today" by validation. |
| `FUND_FUZZY_THRESHOLD` | Optional | `92` | Minimum fuzzy score for a fund match. |
| `INVESTOR_FUZZY_THRESHOLD` | Optional | `90` | Minimum fuzzy score for an investor match. |
| `MATCH_TIE_MARGIN` | Optional | `3` | A leader closer than this to the runner-up is ambiguous. |
| `CHAT_MODEL` | Optional | `claude-sonnet-5-5` | Chat model. |
| `CHAT_MAX_TOKENS` | Optional | `16000` | Chat response limit. |
| `CHAT_CLIENT_MODE` | Optional | `live` | `live`, `replay` or `record` for chat. |
| `CHAT_CASSETTE_DIR` | Optional | `tests/chat_eval/cassettes` | Chat eval cassettes. |
| `MODEL_TIMEOUT_SECONDS` | Optional | `60` | HTTP timeout for every model call. |
| `CORS_ORIGINS` | Optional | the 5173 and 5174 localhost origins | Comma-separated browser origins allowed to call the API. |
| `RECORD_CASSETTES` | Optional | unset | Must be `1` to allow any recording (real API calls). |
| `RUN_LIVE` | Optional | unset | `1` runs the live tests. |
| `SKIP_PERF_TESTS` | Optional | unset | `1` skips the search performance test. |
| `VITE_API_URL` | Optional (frontend) | `http://127.0.0.1:8000` | API address the frontend calls. |

## Known limits

- Only capital calls, distributions and capital account statements are imported. No OCR for scanned pages.
- Matching uses fixed fuzzy thresholds; ambiguous matches always wait for a person.
- Fund and holding totals assume one currency per fund; firm totals are kept per currency.
- Search is keyword only, so paraphrased questions can miss.
- Posted rows cannot be corrected yet, and there is no login.
- Background work runs inside the server process; a restart interrupts it (marked at the next startup).

The full list is in [docs/known-limits.md](docs/known-limits.md). The one-page summary is [docs/writeup.md](docs/writeup.md).
