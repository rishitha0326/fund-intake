import os

from dotenv import load_dotenv

load_dotenv()

# Optional for now; later parts need it for extraction and chat.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./app.db")

# Uploaded PDFs are stored by content hash under this directory (relative to the
# working directory, i.e. backend/ when run with uvicorn).
STORAGE_DIR = os.getenv("STORAGE_DIR", "./storage")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
