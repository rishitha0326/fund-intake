# Fund Transaction Intake

## What this app does
Advisors upload private fund PDFs. The system extracts, validates, and matches them to investor holdings. Staff review drafts before posting. An AI chat answers questions with citations.

## Stack
- Backend: FastAPI, SQLAlchemy, SQLite (FTS5 for search later)
- Frontend: React (Vite)
- Models: claude-sonnet-5-5 (extraction, chat), claude-haiku-5-5 (classification)

## Document rules
- Only three document types: capital_call, distribution, capital_account_statement. Anything else is rejected with an alert.
- Fees and return of capital are line items inside capital call and distribution notices. Store them as transactions linked to the parent document.
- Each statement is its own dated record. The dashboard shows the latest per holding.
- Reject exact duplicates (matching SHA-256) with an alert before calling any model.

## Engineering rules
- Models extract. Code validates and matches. Never trust model math.
- Nothing posts to the ledger without human approval.
- Never commit secrets. Read keys from environment variables only.
- Each part gets its own tests. Do not start the next part until the current tests pass.
- Commit after each part with a message that names the part.

## Commands
- Backend: `cd backend && uvicorn main:app --reload`
- Frontend: `cd frontend && npm run dev`
- Tests: `cd backend && pytest ../tests -q` (Part 1 schema tests: `cd backend && pytest ../tests/test_migrations.py ../tests/test_constraints.py -q`)

## Migrations (Alembic, run from backend/)
- Apply all: `alembic upgrade head`
- Roll back all: `alembic downgrade base`
- New migration after editing models.py: `alembic revision --autogenerate -m "<message>"`
- Check models and migrations agree: `alembic check`
- The app runs `upgrade head` on startup (database.init_db). Never use `create_all`.
- Money columns are integer cents named `*_cents`. Convert with money.to_cents / money.from_cents.

## API (Part 2)
- `POST /documents` (multipart `file`): 201 created `{id, status, filename, sha256, page_count}`; 409 duplicate `{status, existing_document_id, alert_id}` (also writes a `duplicate_document` alert); 422 invalid `{detail}`.
- `GET /documents` newest first; `GET /documents/{id}`; `GET /documents/{id}/file` streams the PDF (404 if missing).
- `GET /alerts` unresolved, newest first; `POST /alerts/{id}/resolve` sets resolved_at (404 if missing).
- Files are stored by content hash at `STORAGE_DIR/<sha[:2]>/<sha>.pdf` (`STORAGE_DIR` env, default `./storage`, gitignored). Upload limit: `config.MAX_UPLOAD_BYTES` (25 MB).
