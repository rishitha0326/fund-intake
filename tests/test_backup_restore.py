"""Part 15: scripts/backup.py and scripts/restore.py on a seeded database with one uploaded document."""
import hashlib
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import config
from conftest import seed_reference_data
from database import get_db, init_db
from fakes_llm import FakeLLM
from fixtures import GOLDEN_FIXTURES
from main import app

sys.path.insert(0, str(Path(config.__file__).parent / "scripts"))
from backup import backup, main as backup_main, table_counts  # noqa: E402
from restore import RestoreRefused, main as restore_main, restore  # noqa: E402


@pytest.fixture
def seeded(tmp_path, storage_tmp, fake_llm, fake_extraction):
    db_path = tmp_path / "source.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    init_db(bind=engine)
    seed_reference_data(engine)
    Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def _db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    fake_llm.client = fake_extraction.client = FakeLLM()
    app.dependency_overrides[get_db] = _db
    pdf, _ = GOLDEN_FIXTURES["capital_call_granite"]()
    r = TestClient(app, headers={"X-Reviewer": "tester"}).post(
        "/documents", files={"file": ("call.pdf", pdf, "application/pdf")})
    app.dependency_overrides.clear()
    assert r.status_code == 202
    engine.dispose()
    return db_path, storage_tmp, pdf, r.json()["sha256"]


def test_backup_then_restore_to_a_new_path_matches(seeded, tmp_path):
    db_path, storage_dir, pdf, sha = seeded
    folder = backup(db_path, storage_dir, tmp_path / "backups", now=datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc))
    assert folder.name == "20261206T120000Z"
    assert (folder / "storage" / sha[:2] / f"{sha}.pdf").is_file()

    source_counts = table_counts(db_path)
    assert source_counts["documents"] == 1 and source_counts["funds"] >= 1 and source_counts["transactions"] >= 1

    target_db, target_storage = tmp_path / "restored" / "app.db", tmp_path / "restored" / "storage"
    result = restore(folder, target_db, target_storage)
    assert result["row_counts"] == source_counts
    restored_pdf = target_storage / sha[:2] / f"{sha}.pdf"
    assert hashlib.sha256(restored_pdf.read_bytes()).hexdigest() == sha == hashlib.sha256(pdf).hexdigest()
    con = sqlite3.connect(target_db)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT sha256 FROM documents").fetchone()[0] == sha
    con.close()


def test_restore_refuses_an_existing_database_without_force(seeded, tmp_path, capsys):
    db_path, storage_dir, _, _ = seeded
    folder = backup(db_path, storage_dir, tmp_path / "backups")
    target = tmp_path / "existing.db"
    target.write_bytes(b"keep me")
    with pytest.raises(RestoreRefused):
        restore(folder, target, tmp_path / "s")
    assert target.read_bytes() == b"keep me"
    assert restore_main([str(folder), "--db", str(target), "--storage", str(tmp_path / "s")]) == 2
    assert "--force" in capsys.readouterr().err
    assert restore_main([str(folder), "--db", str(target), "--storage", str(tmp_path / "s"), "--force"]) == 0
    assert table_counts(target) == table_counts(db_path)


def test_backup_command_line(seeded, tmp_path, capsys):
    db_path, storage_dir, _, _ = seeded
    assert backup_main(["--db", str(db_path), "--storage", str(storage_dir), "--dest", str(tmp_path / "b")]) == 0
    assert "files: 1" in capsys.readouterr().out
    assert len(list((tmp_path / "b").iterdir())) == 1


def test_backup_uses_the_sqlite_backup_api(seeded, tmp_path, monkeypatch):
    """A file copy would be wrong mid-write; the script must go through Connection.backup."""
    import backup as backup_module
    calls = []
    real = backup_module.sqlite_copy
    monkeypatch.setattr(backup_module, "sqlite_copy", lambda s, t: calls.append((s, t)) or real(s, t))
    db_path, storage_dir, _, _ = seeded
    backup_module.backup(db_path, storage_dir, tmp_path / "b")
    assert len(calls) == 1
    assert "shutil.copy" not in Path(backup_module.__file__).read_text().split("def sqlite_copy")[1].split("def ")[0]
