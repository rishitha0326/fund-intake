import os
import sys
import tempfile
from pathlib import Path

# Use a throwaway database so tests never touch backend/app.db.
_tmpdir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_tmpdir) / 'test.db'}"

# Make backend modules importable whether pytest runs from backend/ or the repo root.
BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))
