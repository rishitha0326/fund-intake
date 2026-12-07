"""Migrations run through the real alembic CLI against a temporary SQLite file."""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent / "backend"
ALEMBIC = [sys.executable, "-m", "alembic"]

EXPECTED_TABLES = {
    "funds", "investors", "holdings", "rounds",
    "documents", "document_pages", "transactions", "transaction_edits", "statements", "alerts",
    "chunks", "chunks_fts",  # Part 12; the FTS5 shadow tables chunks_fts_* are left out below
    "chat_sessions", "chat_messages", "chat_eval_runs",  # Part 13
}
FTS_SHADOW = {"chunks_fts_data", "chunks_fts_idx", "chunks_fts_docsize", "chunks_fts_config"}


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "migrate.db"


def run(cmd, db_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}"}
    result = subprocess.run(cmd, cwd=BACKEND, env=env, capture_output=True, text=True)
    assert result.returncode == 0, f"{cmd} failed:\n{result.stdout}\n{result.stderr}"
    return result


def tables(db_path):
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    names = {r[0] for r in rows} - {"alembic_version", "sqlite_sequence"}
    if "chunks_fts" in names:
        assert FTS_SHADOW <= names
    return names - FTS_SHADOW


def counts(db_path):
    with sqlite3.connect(db_path) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in sorted(EXPECTED_TABLES)}


def test_upgrade_head_creates_every_table(db_path):
    run(ALEMBIC + ["upgrade", "head"], db_path)
    assert tables(db_path) == EXPECTED_TABLES


def test_downgrade_base_then_upgrade_round_trips(db_path):
    run(ALEMBIC + ["upgrade", "head"], db_path)
    run(ALEMBIC + ["downgrade", "base"], db_path)
    assert tables(db_path) == set()
    run(ALEMBIC + ["upgrade", "head"], db_path)
    assert tables(db_path) == EXPECTED_TABLES


def test_seed_after_migrations_is_idempotent(db_path):
    run(ALEMBIC + ["upgrade", "head"], db_path)
    run([sys.executable, "seed.py"], db_path)
    first = counts(db_path)
    assert first["funds"] == 3 and first["investors"] == 6 and first["holdings"] == 9
    run([sys.executable, "seed.py"], db_path)
    assert counts(db_path) == first


def test_models_match_migrations(db_path):
    """No drift: autogenerate against a migrated db finds nothing to do."""
    run(ALEMBIC + ["upgrade", "head"], db_path)
    run(ALEMBIC + ["check"], db_path)


def test_classification_migration_keeps_existing_documents_and_pages(db_path):
    """Part 4 adds columns in place. A table rebuild would fail here, because
    document_pages and alerts reference documents and foreign keys are on."""
    run(ALEMBIC + ["upgrade", "23dcf15f1ba3"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "INSERT INTO documents (id, sha256, filename, status) VALUES (1, ?, 'a.pdf', 'uploaded')",
            ("a" * 64,),
        )
        conn.execute(
            "INSERT INTO document_pages (document_id, page_number, text, char_count, has_text) "
            "VALUES (1, 1, 'hello', 5, 0)"
        )
        conn.execute(
            "INSERT INTO alerts (type, severity, document_id, message) VALUES ('x', 'info', 1, 'm')"
        )
    run(ALEMBIC + ["upgrade", "head"], db_path)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT filename, classification_confidence FROM documents").fetchall() == [("a.pdf", None)]
        assert conn.execute("SELECT COUNT(*) FROM document_pages").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE documents SET classification_confidence = 1.5")
    run(ALEMBIC + ["downgrade", "23dcf15f1ba3"], db_path)
    with sqlite3.connect(db_path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
        assert "classification_confidence" not in cols
        assert conn.execute("SELECT COUNT(*) FROM document_pages").fetchone()[0] == 1


def test_pipeline_migration_rebuilds_statements_and_keeps_rows(db_path):
    """Part 8 rebuilds statements (nothing references it) for a nullable
    holding_id and a status CHECK; documents and transactions only gain columns."""
    run(ALEMBIC + ["upgrade", "67ffd29b61ff"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("INSERT INTO funds (id, name, commitment_currency) VALUES (1, 'F', 'USD')")
        conn.execute("INSERT INTO investors (id, name) VALUES (1, 'I')")
        conn.execute("INSERT INTO holdings (id, investor_id, fund_id, commitment_amount_cents) VALUES (1, 1, 1, 100)")
        conn.execute("INSERT INTO documents (id, sha256, filename, status) VALUES (1, ?, 'a.pdf', 'uploaded')",
                     ("a" * 64,))
        conn.execute("INSERT INTO statements (holding_id, document_id, as_of_date, ending_capital_cents) "
                     "VALUES (1, 1, '2026-09-30', 500)")
    run(ALEMBIC + ["upgrade", "head"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        assert conn.execute("SELECT holding_id, status, ending_capital_cents FROM statements").fetchall() == [
            (1, "draft", 500)]
        conn.execute("INSERT INTO statements (holding_id, document_id, as_of_date, ending_capital_cents) "
                     "VALUES (NULL, 1, '2026-06-30', 400)")  # an unmatched draft
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE statements SET status = 'approved'")
        with pytest.raises(sqlite3.IntegrityError):  # foreign keys survived the rebuild
            conn.execute("UPDATE statements SET holding_id = 99")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
        assert {"pipeline_step", "pipeline_error", "pipeline_stop_reason", "pipeline_finished_at"} <= cols
        assert "source_field" in {r[1] for r in conn.execute("PRAGMA table_info(transactions)")}
    run(ALEMBIC + ["downgrade", "67ffd29b61ff"], db_path)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT holding_id, ending_capital_cents FROM statements").fetchall() == [(1, 500)]


def test_retrieval_migration_creates_fts_and_triggers_and_reverts(db_path):
    """Part 12: chunks plus the external-content FTS5 table and its sync triggers.
    Applies on a database with documents, keeps them on downgrade, and leaves no
    chunks_* object behind."""
    run(ALEMBIC + ["upgrade", "f1a2b3c4d5e6"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("INSERT INTO documents (id, sha256, filename, status) VALUES (1, ?, 'a.pdf', 'uploaded')",
                     ("a" * 64,))
    run(ALEMBIC + ["upgrade", "head"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert {"chunks_ai", "chunks_ad", "chunks_au"} <= triggers
        conn.execute("INSERT INTO chunks (document_id, page_number, chunk_index, text, header) "
                     "VALUES (1, 1, 0, 'Wire Instructions café', 'Fund: Granite')")
        match = "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ?"
        assert conn.execute(match, ("cafe",)).fetchall() == [(1,)]  # remove_diacritics 2
        assert conn.execute(match, ("granite",)).fetchall() == [(1,)]  # header column
        conn.execute("UPDATE chunks SET text = 'Distribution notice' WHERE id = 1")
        assert conn.execute(match, ("wire",)).fetchall() == []
        assert conn.execute(match, ("distribution",)).fetchall() == [(1,)]
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
        with pytest.raises(sqlite3.IntegrityError):  # unique (document_id, page_number, chunk_index)
            conn.execute("INSERT INTO chunks (document_id, page_number, chunk_index, text) VALUES (1, 1, 0, 'x')")
        with pytest.raises(sqlite3.IntegrityError):  # documents FK
            conn.execute("INSERT INTO chunks (document_id, page_number, chunk_index, text) VALUES (9, 1, 0, 'x')")
        conn.execute("DELETE FROM chunks")
        assert conn.execute(match, ("distribution",)).fetchall() == []
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('integrity-check')")
    run(ALEMBIC + ["downgrade", "f1a2b3c4d5e6"], db_path)
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'chunks%'").fetchone()[0] == 0
        assert conn.execute("SELECT filename FROM documents").fetchall() == [("a.pdf",)]


def test_chat_tables_constraints(db_path):
    """Part 13: chat_messages.role is CHECKed and session_id references chat_sessions."""
    run(ALEMBIC + ["upgrade", "head"], db_path)
    with sqlite3.connect(db_path) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("INSERT INTO chat_sessions (created_by) VALUES ('Dana')")
        conn.execute("INSERT INTO chat_messages (session_id, role, content) VALUES (1, 'user', 'hi')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO chat_messages (session_id, role, content) VALUES (1, 'system', 'x')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO chat_messages (session_id, role, content) VALUES (99, 'user', 'x')")
