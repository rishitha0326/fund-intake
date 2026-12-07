"""CassetteClient: replay, missing cassettes, record gate, no keys on disk."""
import json
from pathlib import Path

import pytest

from fakes import SequenceClient, extraction_response
from llm_cassette import KEY_PREFIX, CassetteClient, CassetteMissing, RecordingNotAllowed, cassette_key

REQUEST = {"model": "claude-sonnet-5-5", "max_tokens": 10, "system": "s",
           "messages": [{"role": "user", "content": "hi"}], "tools": []}
REPO_CASSETTES = Path(__file__).parent / "cassettes"


class ExplodingClient:
    def create_message(self, **_):
        raise AssertionError("real client called in replay mode")


def test_record_then_replay_without_calling_real_client(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORD_CASSETTES", "1")
    real = SequenceClient(extraction_response({"a": 1}, response_id="msg_1"))
    recorder = CassetteClient(real, "record", prompt_version="v1", cassette_dir=tmp_path)
    recorded = recorder.create_message(**REQUEST)
    assert len(real.calls) == 1
    path = tmp_path / "v1" / f"{cassette_key(REQUEST)}.json"
    stored = json.loads(path.read_text())
    assert set(stored) == {"prompt_version", "key", "request", "response"}
    assert stored["request"] == REQUEST

    replay = CassetteClient(ExplodingClient(), "replay", prompt_version="v1", cassette_dir=tmp_path)
    assert replay.create_message(**REQUEST) == recorded
    assert recorded["id"] == "msg_1"


def test_key_is_order_independent():
    reordered = dict(reversed(list(REQUEST.items())))
    assert cassette_key(reordered) == cassette_key(REQUEST)
    assert cassette_key({**REQUEST, "system": "t"}) != cassette_key(REQUEST)


def test_missing_cassette_raises_with_path(tmp_path):
    client = CassetteClient(None, "replay", prompt_version="v9", cassette_dir=tmp_path)
    with pytest.raises(CassetteMissing) as exc:
        client.create_message(**REQUEST)
    expected = tmp_path / "v9" / f"{cassette_key(REQUEST)}.json"
    assert exc.value.path == expected
    assert str(expected) in str(exc.value)


def test_record_without_env_flag_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("RECORD_CASSETTES", raising=False)
    with pytest.raises(RecordingNotAllowed):
        CassetteClient(SequenceClient(), "record", prompt_version="v1", cassette_dir=tmp_path)


def test_record_scrubs_anything_shaped_like_a_key(tmp_path, monkeypatch):
    monkeypatch.setenv("RECORD_CASSETTES", "1")
    fake_key = KEY_PREFIX + "-" + "x" * 20
    real = SequenceClient(extraction_response({"note": fake_key}))
    CassetteClient(real, "record", prompt_version="v1", cassette_dir=tmp_path).create_message(**REQUEST)
    text = next((tmp_path / "v1").glob("*.json")).read_text()
    assert KEY_PREFIX not in text


def test_no_cassette_in_repo_contains_a_key():
    for path in REPO_CASSETTES.rglob("*") if REPO_CASSETTES.exists() else []:
        if path.is_file():
            assert KEY_PREFIX not in path.read_text("utf-8", errors="ignore"), path


def test_unknown_mode_rejected():
    with pytest.raises(ValueError):
        CassetteClient(None, "live", prompt_version="v1")


def test_auto_mode_is_live_with_a_key_and_replay_without(monkeypatch, fake_extraction):
    fake_extraction.use_real()
    import config
    import extractor
    import llm

    sentinel = object()
    monkeypatch.setattr(llm, "get_client", lambda: sentinel)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "test-key")
    assert extractor.get_extraction_client("auto") is sentinel
    assert extractor.get_extraction_client("live") is sentinel
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", None)
    client = extractor.get_extraction_client("auto")
    assert isinstance(client, CassetteClient) and client.mode == "replay"
    assert isinstance(extractor.get_extraction_client("replay"), CassetteClient)

