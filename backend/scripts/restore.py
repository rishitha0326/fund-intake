"""Restore a backup made by scripts/backup.py (Part 15).

    cd backend && python scripts/restore.py ../backups/<timestamp> --db app.db --storage ./storage [--force]

Refuses to run when the target database exists, unless --force is passed (the
existing database is then replaced). Stored PDFs are copied into the target
storage directory; files are named by content hash, so existing files with the
same name are identical. After restoring, row counts and file hashes are
checked against the backup's manifest.json; any difference is an error.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backup import default_db_path, default_storage_dir, file_hashes, sqlite_copy, table_counts  # noqa: E402


class RestoreRefused(Exception):
    pass


def restore(folder: Path, db_path: Path, storage_dir: Path, force: bool = False) -> dict:
    folder, db_path, storage_dir = Path(folder), Path(db_path), Path(storage_dir)
    manifest_path = folder / "manifest.json"
    if not (folder / "app.db").is_file() or not manifest_path.is_file():
        raise RestoreRefused(f"{folder} is not a backup folder (needs app.db and manifest.json)")
    if db_path.exists() and not force:
        raise RestoreRefused(f"Target database {db_path} exists. Pass --force to replace it.")
    manifest = json.loads(manifest_path.read_text())

    db_path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm", "-journal"):  # a stale WAL would be replayed onto the restored file
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    sqlite_copy(folder / "app.db", db_path)
    if (folder / "storage").is_dir():
        shutil.copytree(folder / "storage", storage_dir, dirs_exist_ok=True)

    counts = table_counts(db_path)
    hashes = file_hashes(storage_dir)
    problems = [f"table {t}: {counts.get(t)} rows, backup had {n}"
                for t, n in manifest["row_counts"].items() if counts.get(t) != n]
    problems += [f"file {f}: {'missing' if f not in hashes else 'hash differs'}"
                 for f, h in manifest["files"].items() if hashes.get(f) != h]
    if problems:
        raise RuntimeError("Restore check failed: " + "; ".join(problems))
    return {"row_counts": counts, "files": len(manifest["files"])}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("backup", type=Path, help="backups/<timestamp> folder")
    ap.add_argument("--db", type=Path, help="target SQLite database (default: DATABASE_URL)")
    ap.add_argument("--storage", type=Path, help="target storage directory (default: STORAGE_DIR)")
    ap.add_argument("--force", action="store_true", help="replace an existing target database")
    args = ap.parse_args(argv)
    try:
        result = restore(args.backup, args.db or default_db_path(), args.storage or default_storage_dir(), args.force)
    except RestoreRefused as e:
        print(f"Refused: {e}", file=sys.stderr)
        return 2
    print(f"Restored {args.backup}: {sum(result['row_counts'].values())} rows in "
          f"{len(result['row_counts'])} tables, {result['files']} files; counts and hashes match the manifest.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
