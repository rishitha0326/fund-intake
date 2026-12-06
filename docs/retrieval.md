# Retrieval (Part 12)

The chat (Part 13) answers figures from SQL (Part 10 totals and the
transactions table) and quotes and cites document text through this index.
No model calls happen anywhere in this layer.

## Decision: keyword search, no embeddings (yet)

Search is SQLite FTS5 with BM25 ranking. No embeddings, no vector store, no new
API key.

- The questions the chat gets are mostly about named things (a fund, an
  investor, a notice number, "wire instructions", "management fee") that appear
  word for word in the documents. Keyword search finds those exactly and
  explains why a chunk matched.
- It runs inside the SQLite database we already have, in the same transactions
  as the rest of the pipeline, with nothing to keep in sync outside it.
- It is deterministic and testable without a network.

Embeddings are deferred, not rejected. Add them if the Part 13 chat eval shows
keyword search missing paraphrased questions (see "Weak spots" below). The
chunk table is already the right unit to embed.

## Schema (migration c7d2e9a1b4f3)

- `chunks`: id, document_id (FK documents, indexed), page_number, chunk_index
  (0-based within the page), text, header, char_start, char_end, created_at.
  Unique (document_id, page_number, chunk_index). `text` is exactly
  `document_pages.text[char_start:char_end]`.
- `chunks_fts`: FTS5 external-content table (`content='chunks'`,
  `content_rowid='id'`) with columns `text` and `header`, tokenizer
  `unicode61 remove_diacritics 2` (so "cafe" finds "café").
- Triggers `chunks_ai`, `chunks_ad`, `chunks_au` keep `chunks_fts` in sync on
  insert, delete and update (the standard external-content triggers).
- `header` is a column of `chunks` as well (not only of the FTS table): an
  external-content FTS5 table reads every column it indexes from the content
  table by name (for `snippet()`, `rebuild`, `integrity-check`, and the delete
  trigger needs the old value), so the header has to live there.
- `migrations/env.py` tells autogenerate to ignore `chunks_fts*`, which are
  created by raw SQL and have no model.
- Check the index at any time:
  `sqlite3 backend/app.db "INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check');"`

## Chunking (`backend/retrieval/chunking.py`)

`chunk_page(page_number, text, max_chars=800, overlap=120, has_text=True)`:

- A page that fits in 800 characters is one chunk (every golden page does).
- Otherwise split on blank lines, packing whole paragraphs greedily. A paragraph
  over the limit is split on line breaks, then sentence ends, then spaces, each
  only when needed. Lines that fit are never split; nothing is cut inside a
  word (a word over 800 characters is a chunk of its own).
- Overlap only between the pieces of one split paragraph: each continuation
  starts up to 120 characters earlier, at a word start. Those pieces are sized
  to 680 characters so the chunk stays within 800.
- `has_text=False` pages (scans) and empty or whitespace-only text give no
  chunks.

`build_header(document, fund, investor, holding)` returns, for example,
`Fund: Granite Peak Capital Partners III | Investor: Alder Family Trust | Type: capital_call | Notice: 2026-11-14`
(`As of:` for statements). Fund and investor come only from the Part 7 match;
an unmatched fund or investor is omitted, never filled in from the model's
extraction, so the header never states an unverified identity. The date comes
from the stored extraction (notice_date, or as_of_date for statements).

## Indexing (`backend/retrieval/indexing.py`)

- `index_document(document_id, db)` deletes the document's chunks and inserts
  new ones from `document_pages` in one transaction. Idempotent.
- Pipeline step `index` runs after `match` and before `create_drafts`, so the
  header has the matched names. `pipeline.finalize` (after the manual classify,
  extract, validate, match and override endpoints) reindexes too, so headers
  follow a manual override. Reprocess rebuilds the chunks.
- A run that stops early (classification or extraction needs review) still
  indexes the page text, with whatever header is available, so the document can
  be found. Rejected documents are not indexed and search never returns them.
- `POST /documents/{id}/index` rebuilds one document in any status (the index
  never touches the ledger). `python scripts/reindex_all.py` rebuilds every
  document, e.g. right after the migration.

## Search (`backend/retrieval/search.py`)

`search_chunks(query, filters, limit=8, db)`:

- The query never reaches FTS5 syntax: every character that is not a letter or
  digit is a separator (as in the tokenizer), the operators `AND`, `OR`, `NOT`,
  `NEAR` (capitals, as FTS5 reads them) are dropped, each remaining term is
  quoted and the terms are joined with spaces (implicit AND, every term must
  appear in the text or the header). At most 300 characters; repeated terms
  kept once. Nothing left means no hits.
- Ranking `bm25(chunks_fts)`; the hit's `score` is `-bm25` (higher is better).
  Scores are relative to the current corpus and near zero for terms that appear
  in almost every chunk; compare them only within one result list.
- Order: score, then document_id, page_number, chunk_index, chunk id, so the
  same query always gives the same list.
- `snippet()` marks matched terms with `[` and `]` and picks the best column, so
  a header-only match shows the header.
- Filters (AND): fund_id, holding_id, investor_id (through the document's
  holding), doc_type, date_from/date_to (notice_date or as_of_date from the
  extraction), posted_only (at least one posted transaction or statement).
- limit defaults to 8, capped at 25.

## API

- `GET /search?q=&fund_id=&holding_id=&investor_id=&doc_type=&date_from=&date_to=&posted_only=&limit=`
  returns `{"query": <sanitized>, "hits": [{chunk_id, document_id, filename, doc_type, page_number, snippet, score, char_start, char_end, fund_id, holding_id}]}`.
  Invalid dates and unknown doc_type are 422.
- `GET /documents/{id}/chunks` lists a document's chunks (page_number,
  chunk_index, offsets, header, text) for debugging.
- `POST /documents/{id}/index` rebuilds them (404 if the document is missing).

## Weak spots of keyword search for the chat

- Paraphrase: "how much was I asked to wire" does not match "Total Amount Due"
  or "Drawdown Request"; "payout" does not match "distribution". Every term must
  appear, so one unmatched word in a long question gives zero hits. The chat
  should search with a few key nouns, not the whole question, and retry with
  fewer terms when nothing comes back.
- No stemming: "distributions" does not match "distribution", "called" does not
  match "call". (FTS5's porter tokenizer would handle English plurals and verb
  forms at the cost of coarser matches; deferred, to be judged by the Part 13 eval.)
- Typos and spelling variants: "Aldar Family Trust", "Grannite" find nothing.
  Fund aliases (`GPCP III`, `Granite Peak III`) only match if the page prints
  them, since the header holds the canonical name only.
- Numbers: "$62,500.00" is tokenized as `62`, `500`, `00`; "62500" does not
  match it, and searching amounts is unreliable. Figures should come from SQL.
- Dates are written many ways ("20 November 2026", "November 14, 2026",
  "2026-11-14"); only the ISO date in the header is consistent. Use the
  date filters, not date words.
- Words present in almost every chunk ("capital", "fund", "investor") score
  near zero and do not help ranking.
- Unmatched documents (for example Cedar Ridge in the goldens, whose fund is not
  in the seed data) have no fund or investor in the header, so only their page
  text can be found, and fund, holding and investor filters exclude them.
