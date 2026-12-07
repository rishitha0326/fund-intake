"""Record and replay Claude responses ("cassettes").

A cassette is one JSON file holding a request and the response it got. The key
is sha256 of the canonical JSON of the request (model, system, messages, tools
and the other parameters), so any change to the prompt, schema, model, pages or
retry text gives a new key. The prompt version is the directory.

    tests/cassettes/<prompt_version>/<key>.json

CassetteClient has the same create_message surface as llm.LLMClient:
- replay (default): return the recorded response; never calls the real client.
  A missing cassette raises CassetteMissing naming the file to record.
- record: call the real client, write the cassette, return the response. Only
  allowed with RECORD_CASSETTES=1 in the environment.

Responses are returned as plain dicts in both modes, so callers see the same
shape whether the response came from the API or from disk.
"""
import hashlib
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import config

MODES = ("replay", "record")
# Requests never carry the key (it is a header), but scrub anything shaped like
# one before writing, so a cassette can never leak it.
# The prefix is assembled so the literal never appears in source (the pre-commit
# grep for it stays meaningful).
KEY_PREFIX = "sk-" + "ant"
_API_KEY_RE = re.compile(re.escape(KEY_PREFIX) + r"-[A-Za-z0-9_\-]+")


class CassetteMissing(LookupError):
    def __init__(self, path: Path):
        self.path = Path(path)
        super().__init__(
            f"No cassette recorded for this request. Expected file: {self.path}. "
            "Record it with: cd backend && RECORD_CASSETTES=1 python scripts/record_cassettes.py"
        )


class RecordingNotAllowed(RuntimeError):
    pass


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def cassette_key(request: dict) -> str:
    return hashlib.sha256(canonical_json(request).encode("utf-8")).hexdigest()


def cassette_path(request: dict, prompt_version: str, cassette_dir: str | Path | None = None) -> Path:
    root = Path(cassette_dir or config.CASSETTE_DIR)
    return root / prompt_version / f"{cassette_key(request)}.json"


def to_jsonable(obj: Any) -> Any:
    """SDK Message objects, SimpleNamespace test doubles and dicts all become plain JSON data."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    if isinstance(obj, SimpleNamespace):
        return {k: to_jsonable(v) for k, v in vars(obj).items()}
    if isinstance(obj, dict):
        return {k: to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(v) for v in obj]
    return obj


def redact_api_keys(text: str) -> str:
    return _API_KEY_RE.sub("[REDACTED]", text)


class CassetteClient:
    def __init__(self, real_client, mode: str = "replay", *, prompt_version: str,
                 cassette_dir: str | Path | None = None):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
        if mode == "record":
            if os.getenv("RECORD_CASSETTES") != "1":
                raise RecordingNotAllowed("Record mode needs RECORD_CASSETTES=1 in the environment.")
            if real_client is None:
                raise ValueError("Record mode needs a real client.")
        self.real_client = real_client
        self.mode = mode
        self.prompt_version = prompt_version
        self.cassette_dir = cassette_dir
        self.recorded: list[Path] = []  # files written in record mode

    def path_for(self, request: dict) -> Path:
        return cassette_path(request, self.prompt_version, self.cassette_dir)

    def create_message(self, **params: Any) -> dict:
        return self._call("create_message", params)

    def stream_message(self, **params: Any) -> dict:
        """Same cassette as create_message (streaming is transport, not part of the
        request key); record mode streams from the real client."""
        return self._call("stream_message", params)

    def _call(self, method: str, params: dict) -> dict:
        request = to_jsonable(params)
        path = self.path_for(request)
        if self.mode == "replay":
            if not path.is_file():
                raise CassetteMissing(path)
            return json.loads(path.read_text("utf-8"))["response"]

        response = to_jsonable(getattr(self.real_client, method)(**params))
        cassette = {"prompt_version": self.prompt_version, "key": path.stem,
                    "request": request, "response": response}
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(redact_api_keys(json.dumps(cassette, indent=2, sort_keys=True, ensure_ascii=False)) + "\n", "utf-8")
        self.recorded.append(path)
        return response
