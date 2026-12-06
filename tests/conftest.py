import os
import sys
import tempfile
from pathlib import Path

# Use a throwaway database so tests never touch backend/app.db.
_tmpdir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmpdir) / 'test.db'}"
# ...and never write uploads to backend/storage.
os.environ["STORAGE_DIR"] = str(Path(_tmpdir) / "storage")

# Make backend modules importable whether pytest runs from backend/ or the repo root.
BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))


import io  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture
def make_pdf():
    """Build a small valid PDF in memory. No binary fixtures are committed."""
    from pypdf import PdfWriter

    def _make(pages: int = 1, marker: str = "") -> bytes:
        writer = PdfWriter()
        for _ in range(pages):
            writer.add_blank_page(width=612, height=792)
        if marker:  # vary the bytes (and so the hash) between PDFs
            writer.add_metadata({"/Title": marker})
        buf = io.BytesIO()
        writer.write(buf)
        return buf.getvalue()

    return _make


@pytest.fixture
def storage_tmp(tmp_path, monkeypatch):
    import config

    path = tmp_path / "storage"
    monkeypatch.setattr(config, "STORAGE_DIR", str(path))
    return path
