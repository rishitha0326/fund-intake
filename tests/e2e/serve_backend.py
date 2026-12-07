"""Backend for the E2E tests: the real app on a temporary database, with no
live model calls.

    python tests/e2e/serve_backend.py <port>

The caller sets DATABASE_URL and STORAGE_DIR to a temporary directory (never
backend/app.db or ./storage). This script:

- blanks ANTHROPIC_API_KEY before config loads backend/.env (load_dotenv never
  overrides a variable that is already set), so the real client cannot be built;
- replaces llm.get_client with tests/fakes_llm.FakeLLM, which answers the Haiku
  classification call for the generated fixtures (unsupported for anything else);
- leaves extraction on the normal cassette replay client (tests/cassettes), so
  the Sonnet extraction responses are the real recorded ones;
- replaces agent.client.get_chat_client with tests/fakes_chat.SearchAndCiteChatClient
  (Part 14): the chat endpoints, tools, grounding and SSE are real, the model is a
  fake that searches documents and cites the first page found;
- runs the migrations (alembic upgrade head) and the seed, then serves uvicorn.
"""
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ.setdefault("TODAY_OVERRIDE", "2026-12-06")
os.environ["EXTRACTION_CLIENT_MODE"] = "replay"
for var in ("DATABASE_URL", "STORAGE_DIR"):
    if var not in os.environ:
        sys.exit(f"{var} must be set (a temporary path) before starting the E2E backend")
if "app.db" in os.environ["DATABASE_URL"]:
    sys.exit("Refusing to run the E2E backend against app.db")

sys.path[:0] = [str(REPO / "backend"), str(REPO / "tests")]

import llm  # noqa: E402
from fakes_llm import FakeLLM  # noqa: E402

_fake = FakeLLM()
llm.get_client = lambda: _fake

from agent import client as chat_client  # noqa: E402
from fakes_chat import SearchAndCiteChatClient  # noqa: E402

_chat = SearchAndCiteChatClient()
chat_client.get_chat_client = lambda *a, **k: _chat

import uvicorn  # noqa: E402

from main import app  # noqa: E402
from seed import seed  # noqa: E402

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8001
    print("seed:", seed(), flush=True)  # seed() runs init_db (upgrade head) first
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
