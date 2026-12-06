"""Content-addressed storage for uploaded PDFs.

Files live at STORAGE_DIR/<sha[:2]>/<sha>.pdf. The uploaded filename is never
used on disk; only the hash is.
"""
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import config


@dataclass(frozen=True)
class StoredFile:
    sha256: str
    storage_path: str  # relative to STORAGE_DIR, e.g. "ab/ab12....pdf"
    size: int
    created: bool  # False when a file with this hash was already on disk


def storage_dir() -> Path:
    """Read config at call time so tests (and env changes) can point it elsewhere."""
    path = Path(config.STORAGE_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def sha256_hex(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def relative_path_for(sha: str) -> str:
    return f"{sha[:2]}/{sha}.pdf"


def absolute_path(storage_path: str) -> Path:
    root = storage_dir().resolve()
    path = (root / storage_path).resolve()
    if root not in path.parents:
        raise ValueError(f"storage path escapes STORAGE_DIR: {storage_path}")
    return path


def save_upload(file_bytes: bytes) -> StoredFile:
    sha = sha256_hex(file_bytes)
    rel = relative_path_for(sha)
    dest = storage_dir() / rel
    if dest.exists():
        return StoredFile(sha, rel, len(file_bytes), created=False)

    dest.parent.mkdir(parents=True, exist_ok=True)
    # Write to a temp file in the same directory, then rename atomically, so a
    # crash never leaves a partial file at the final path.
    fd, tmp = tempfile.mkstemp(dir=dest.parent, prefix=".upload-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(file_bytes)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, dest)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return StoredFile(sha, rel, len(file_bytes), created=True)


def delete_file(storage_path: str) -> None:
    absolute_path(storage_path).unlink(missing_ok=True)
