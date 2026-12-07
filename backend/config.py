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

# extractor.get_extraction_client: "auto" (default) calls the API live when
# ANTHROPIC_API_KEY is set and replays cassettes otherwise; "live" always calls
# the API; "replay" serves recorded responses only and never touches the API;
# "record" calls the API and writes cassettes, and also needs RECORD_CASSETTES=1.
EXTRACTION_CLIENT_MODE = os.getenv("EXTRACTION_CLIENT_MODE", "auto")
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

# ---- Chat agent (Part 13) ---------------------------------------------------------
CHAT_MODEL = os.getenv("CHAT_MODEL", "claude-sonnet-5-5")
CHAT_MAX_TOKENS = int(os.getenv("CHAT_MAX_TOKENS", "16000"))  # thinking counts toward it; answers are short
# live: the real API (the app). replay: cassettes only, never the API (eval, default
# for run_eval.py). record: real API + write cassettes, needs RECORD_CASSETTES=1.
CHAT_CLIENT_MODE = os.getenv("CHAT_CLIENT_MODE", "live")
CHAT_CASSETTE_DIR = os.getenv("CHAT_CASSETTE_DIR", os.path.join(_REPO_ROOT, "tests", "chat_eval", "cassettes"))
CHAT_MAX_TOOL_ROUNDS = 6
CHAT_HISTORY_TURNS = 10
CHAT_MAX_MESSAGE_CHARS = 2000
CHAT_MAX_TURNS_PER_SESSION = 100
CHAT_RETRY_DELAY_SECONDS = 2.0  # same rule as MODEL_RETRY_DELAY_SECONDS below

# ---- Model calls, all call sites (Part 15) ------------------------------------------
# Every Messages API call (classify, extract, extract_repair, chat) uses this HTTP
# timeout and is retried once, after MODEL_RETRY_DELAY_SECONDS, on a connection
# error, timeout, 429 or 5xx. The SDK's own retries are off (max_retries=0), so the
# rule is exactly "once, after 2 seconds" everywhere.
MODEL_TIMEOUT_SECONDS = float(os.getenv("MODEL_TIMEOUT_SECONDS", "60"))
MODEL_RETRY_DELAY_SECONDS = 2.0

# ---- CORS (Part 15) ------------------------------------------------------------------
# Comma-separated origins. 5173: vite dev server; 5174: vite preview (E2E). Never "*".
CORS_ORIGINS = [o.strip() for o in os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174",
).split(",") if o.strip()]

# Prices in USD per million tokens, used only for the /chat/usage and /usage/*
# estimates (Part 13; Haiku added in Part 15).
# Checked 2026-12-06 on https://platform.claude.com/docs/en/about-claude/pricing
# (Claude Sonnet 5.5: input $2, 5-minute cache write $2.50, cache hit $0.10
# (0.05x input), output $10; no long-context surcharge). Re-check before relying
# on the estimate.
CHAT_PRICES_CHECKED_ON = "2026-12-06"
CHAT_PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
# Part 15 re-checked the same page on 2026-12-06: Sonnet 5.5 unchanged; Claude Haiku
# 5.5 is input $0.10, 5-minute cache write $0.125, cache hit $0.01, output $0.50 for
# prompts up to 100,000 tokens (over 100,000 tokens it is 5x those; classification
# sends at most 6,000 characters, so the higher tier never applies here).
MODEL_PRICES_CHECKED_ON = CHAT_PRICES_CHECKED_ON
MODEL_PRICES_SOURCE = CHAT_PRICES_SOURCE
MODEL_PRICES_USD_PER_MTOK = {
    "claude-sonnet-5-5": {"input": "2.00", "cache_write_5m": "2.50", "cache_read": "0.10", "output": "10.00"},
    "claude-haiku-5-5": {"input": "0.10", "cache_write_5m": "0.125", "cache_read": "0.01", "output": "0.50"},
}
CHAT_PRICES_USD_PER_MTOK = MODEL_PRICES_USD_PER_MTOK
