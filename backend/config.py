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

# ---- Extraction (Part 5) ------------------------------------------------------
EXTRACTION_MODEL = os.getenv("EXTRACTION_MODEL", "claude-sonnet-5-5")

# Extraction calls go through llm_cassette.CassetteClient. "replay" (default)
# serves recorded responses only and never touches the API; "record" calls the
# API and writes cassettes, and also needs RECORD_CASSETTES=1.
EXTRACTION_CLIENT_MODE = os.getenv("EXTRACTION_CLIENT_MODE", "replay")
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CASSETTE_DIR = os.getenv("CASSETTE_DIR", os.path.join(_REPO_ROOT, "tests", "cassettes"))

# ---- Validation (Part 6) --------------------------------------------------------
# A non-null extracted value below this confidence gets a low_confidence_field warning.
FIELD_CONFIDENCE_THRESHOLD = float(os.getenv("FIELD_CONFIDENCE_THRESHOLD", "0.85"))


def _optional_date(name: str):
    from datetime import date

    raw = os.getenv(name)
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise ValueError(f"{name} must be an ISO date (YYYY-MM-DD), got {raw!r}") from None


# When set, validation uses this as "today" (future_date checks); otherwise the real date.
TODAY_OVERRIDE = _optional_date("TODAY_OVERRIDE")

# ---- Matching (Part 7) ----------------------------------------------------------
# rapidfuzz scores (0-100). A fuzzy match needs the threshold AND a lead of at
# least MATCH_TIE_MARGIN points over the runner-up; otherwise it is ambiguous.
# Ambiguous matches never auto-resolve.
FUND_FUZZY_THRESHOLD = float(os.getenv("FUND_FUZZY_THRESHOLD", "92"))
INVESTOR_FUZZY_THRESHOLD = float(os.getenv("INVESTOR_FUZZY_THRESHOLD", "90"))
MATCH_TIE_MARGIN = float(os.getenv("MATCH_TIE_MARGIN", "3"))
