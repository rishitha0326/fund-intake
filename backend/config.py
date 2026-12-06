import os

from dotenv import load_dotenv

load_dotenv()

# Read from the environment (backend/.env locally). Never hard-code or log it.
# llm.get_client() raises a clear error when it is missing.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")

# Model ids, exactly as specified in CLAUDE.md.
CLASSIFIER_MODEL = "claude-haiku-5-5"

# A supported type at or above this confidence goes straight to extraction;
# below it, the document goes to human review.
CLASSIFICATION_THRESHOLD = float(os.getenv("CLASSIFICATION_THRESHOLD", "0.8"))
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")

# Uploaded PDFs are stored by content hash under this directory (relative to the
# working directory, i.e. backend/ when run with uvicorn).
STORAGE_DIR = os.getenv("STORAGE_DIR", "./storage")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
