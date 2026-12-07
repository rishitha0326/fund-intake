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


def pytest_ignore_collect(collection_path, config):
    """The browser tests in tests/e2e start servers and run separately:
    `pytest ../tests/e2e -q`. A plain `pytest ../tests -q` skips the folder."""
    if collection_path.name == "e2e" and collection_path.is_dir():
        if not any("e2e" in str(arg) for arg in config.args):
            return True
    return None


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "live: calls the real Claude API (skipped unless RUN_LIVE=1 and ANTHROPIC_API_KEY are set)"
    )


@pytest.fixture(autouse=True)
def fake_llm(request, monkeypatch):
    """No test reaches the real Claude client unless it is marked live.

    llm.get_client returns a FakeClassifierClient (capital_call, 0.95 by
    default; tests replace fake_llm.client to change it), and constructing the
    real LLMClient fails loudly.
    """
    if request.node.get_closest_marker("live"):
        yield None
        return
    import llm
    from fakes import FakeClassifierClient

    holder = type("FakeLLM", (), {})()
    holder.client = FakeClassifierClient()
    holder.get_client_calls = 0
    holder.real_get_client = llm.get_client  # raises on a missing key before building anything

    def _get_client():
        holder.get_client_calls += 1
        return holder.client

    def _no_real_client(*_a, **_k):
        raise AssertionError("A test tried to construct the real Anthropic client")

    monkeypatch.setattr(llm, "get_client", _get_client)
    monkeypatch.setattr(llm.LLMClient, "__init__", _no_real_client)
    yield holder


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


@pytest.fixture(autouse=True)
def fake_extraction(request, monkeypatch):
    """Uploads never read real cassettes or call the API unless a test opts in.

    extractor.get_extraction_client returns fake_extraction.client (a
    FakeExtractionClient that returns the golden values for the requested type).
    Tests set fake_extraction.client to change that, or fake_extraction.use_real()
    to go back to the real client, in replay mode (never the API).
    """
    if request.node.get_closest_marker("live"):
        yield None
        return
    import config
    import extractor
    from fakes import FakeExtractionClient

    # The app default ("auto") goes live when backend/.env has a key; tests replay.
    monkeypatch.setattr(config, "EXTRACTION_CLIENT_MODE", "replay")
    holder = type("FakeExtraction", (), {})()
    holder.client = FakeExtractionClient()
    real = extractor.get_extraction_client
    holder.use_real = lambda: monkeypatch.setattr(extractor, "get_extraction_client", real)
    monkeypatch.setattr(extractor, "get_extraction_client", lambda *a, **k: holder.client)
    yield holder


@pytest.fixture(autouse=True)
def fake_chat(request, monkeypatch):
    """The chat agent never reaches the real API in tests: agent.client.get_chat_client
    returns fake_chat.client (a ScriptedChatClient with an empty script, which fails
    if called). Tests set fake_chat.client to script the model."""
    if request.node.get_closest_marker("live"):
        yield None
        return
    from agent import client as chat_client
    from fakes_chat import ScriptedChatClient

    holder = type("FakeChat", (), {})()
    holder.client = ScriptedChatClient()
    monkeypatch.setattr(chat_client, "get_chat_client", lambda *a, **k: holder.client)
    yield holder


def seed_reference_data(engine):
    """The Part 0 sample funds, investors and holdings (seed.py). The Granite
    golden fixtures name Granite Peak III and Alder Family Trust (ACC-1001), so
    uploads into a seeded database match fully (Part 7)."""
    from sqlalchemy.orm import Session

    from seed import seed_session

    with Session(engine) as db:
        seed_session(db)


# ---- Part 15: every write endpoint needs X-Reviewer ------------------------------
# Test clients send {"X-Reviewer": "tester"} by default (TestClient(app, headers=...)).
# without_reviewer(client) removes that default for a block, to test the 400.
from contextlib import contextmanager  # noqa: E402


@contextmanager
def without_reviewer(client):
    saved = client.headers.pop("X-Reviewer", None)
    try:
        yield client
    finally:
        if saved is not None:
            client.headers["X-Reviewer"] = saved
