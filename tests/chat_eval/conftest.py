"""Lets `pytest ../tests/chat_eval` run on its own: without an ini file pytest
does not load tests/conftest.py for that path, so load it here (temp database,
backend on sys.path, and the fixtures that block real model calls)."""
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent.parent
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from conftest import fake_chat, fake_extraction, fake_llm, make_pdf, storage_tmp  # noqa: E402,F401


def pytest_configure(config):
    config.addinivalue_line("markers", "live: calls the real Claude API (skipped unless RUN_LIVE=1)")
