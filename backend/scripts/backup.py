"""Back up the database and the stored PDFs (Part 15).

    cd backend && python scripts/backup.py [--db app.db] [--storage ./storage] [--dest ../backups]

Writes <dest>/<UTC timestamp>/ with:
- app.db       a consistent copy made with SQLite's online backup API (safe while the app runs)
- storage/     a copy of the storage directory (PDFs named by content hash)
- manifest.json  row counts per table and the SHA-256 of every stored file, for checking a restore

backups/ is gitignored. Defaults come from DATABASE_URL and STORAGE_DIR (backend/.env).
"""
import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
REPO = BACKEND.parent
DEFAULT_DEST = REPO / "backups"


def default_db_path() -> Path:
    import config
    url = config.DATABASE_URL
    if not url.startswith("sqlite:///"):
        raise SystemExit(f"Only SQLite databases can be backed up by this script, got {url!r}")
    return Path(url[len("sqlite:///"):])


def default_storage_dir() -> Path:
    import config
    return Path(config.STORAGE_DIR)


def sqlite_copy(source: Path, target: Path) -> None:
    """Copy with the SQLite backup API (page by page, consistent), never a file copy."""
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def table_counts(db_path: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        names = [r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "AND name NOT LIKE 'chunks_fts_%' ORDER BY name")]
        return {n: con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names}
    finally:
        con.close()


def file_hashes(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def backup(db_path: Path, storage_dir: Path, dest_root: Path, now: datetime | None = None) -> Path:
    db_path, storage_dir = Path(db_path), Path(storage_dir)
    if not db_path.is_file():
        raise FileNotFoundError(f"Database not found: {db_path}")
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    folder = Path(dest_root) / stamp
    folder.mkdir(parents=True, exist_ok=False)
    sqlite_copy(db_path, folder / "app.db")
    if storage_dir.is_dir():
        shutil.copytree(storage_dir, folder / "storage")
    else:
        (folder / "storage").mkdir()
    manifest = {
        "created_at": stamp,
        "source_db": str(db_path.resolve()),
        "source_storage": str(storage_dir.resolve()),
        "row_counts": table_counts(folder / "app.db"),
        "files": file_hashes(folder / "storage"),
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return folder


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, help="SQLite database (default: DATABASE_URL)")
    ap.add_argument("--storage", type=Path, help="storage directory (default: STORAGE_DIR)")
    ap.add_argument("--dest", type=Path, default=DEFAULT_DEST, help=f"backup root (default: {DEFAULT_DEST})")
    args = ap.parse_args(argv)
    folder = backup(args.db or default_db_path(), args.storage or default_storage_dir(), args.dest)
    manifest = json.loads((folder / "manifest.json").read_text())
    print(f"Backup written to {folder}")
    print(f"  tables: {len(manifest['row_counts'])}, rows: {sum(manifest['row_counts'].values())}, "
          f"files: {len(manifest['files'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
