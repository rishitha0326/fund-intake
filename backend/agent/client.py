"""The Claude client the chat agent uses.

CHAT_CLIENT_MODE: live (the app; the real API through llm.LLMClient with SDK
retries off, because run_turn retries once itself), replay (cassettes only,
never the API) or record (real API plus cassettes; needs RECORD_CASSETTES=1).
Tests replace get_chat_client (conftest fixture fake_chat).
"""
import config
import llm
from agent.prompts import CHAT_PROMPT_VERSION
from llm_cassette import CassetteClient


def real_client():
    key = config.ANTHROPIC_API_KEY
    if not key:
        raise llm.MissingAPIKeyError("ANTHROPIC_API_KEY is not set. Add it to backend/.env or the environment.")
    # Same timeout as every call site; run_turn retries once itself, so no retry here.
    return llm.LLMClient(api_key=key, retry_once=False)


def get_chat_client(mode: str | None = None):
    mode = mode or config.CHAT_CLIENT_MODE
    if mode == "live":
        return real_client()
    if mode == "replay":
        return CassetteClient(None, "replay", prompt_version=CHAT_PROMPT_VERSION,
                              cassette_dir=config.CHAT_CASSETTE_DIR)
    if mode == "record":
        return CassetteClient(real_client(), "record", prompt_version=CHAT_PROMPT_VERSION,
                              cassette_dir=config.CHAT_CASSETTE_DIR)
    raise ValueError(f"CHAT_CLIENT_MODE must be live, replay or record, got {mode!r}")
