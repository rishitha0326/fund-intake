"""Record extraction cassettes for every golden fixture (Part 5). Calls the real API.

    cd backend && RECORD_CASSETTES=1 python scripts/record_cassettes.py

Writes tests/cassettes/<EXTRACTION_PROMPT_VERSION>/<key>.json and prints the
input / output token counts and an estimated cost for each fixture. The key is
read through config (backend/.env) and is never printed or stored.
"""
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.path.insert(0, str(BACKEND.parent / "tests"))

import config  # noqa: E402
from eval_extraction import score  # noqa: E402
from extraction_text import extract_pages  # noqa: E402
from extractor import EXTRACTION_PROMPT_VERSION, ExtractionError, extract_document, get_extraction_client  # noqa: E402
from fixtures import GOLDEN_FIXTURES  # noqa: E402

# USD per million tokens, Anthropic first-party list price for claude-sonnet-5-5.
PRICES = {"claude-sonnet-5-5": (2.00, 10.00)}


class UsageTap:
    """Passes calls through to the cassette client and sums token usage."""

    def __init__(self, inner):
        self.inner = inner
        self.input_tokens = 0
        self.output_tokens = 0
        self.calls = 0

    def create_message(self, **params):
        response = self.inner.create_message(**params)
        usage = response.get("usage") or {}
        self.input_tokens += usage.get("input_tokens", 0)
        self.output_tokens += usage.get("output_tokens", 0)
        self.calls += 1
        return response


def main() -> int:
    price_in, price_out = PRICES[config.EXTRACTION_MODEL]
    cassettes = get_extraction_client("record")
    print(f"model={config.EXTRACTION_MODEL} prompt_version={EXTRACTION_PROMPT_VERSION}")
    total_in = total_out = 0
    total_cost = 0.0
    failures = 0
    for name, generate in GOLDEN_FIXTURES.items():
        pdf, expected = generate()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f"{name}.pdf"
            path.write_bytes(pdf)
            pages = extract_pages(path)
        tap = UsageTap(cassettes)
        try:
            result = extract_document(expected["doc_type"], pages, pdf, tap)
            report = score(result.extraction, expected)
            outcome = report.summary()
        except ExtractionError as e:
            failures += 1
            outcome = f"EXTRACTION FAILED: {str(e)[:200]}"
        cost = tap.input_tokens / 1e6 * price_in + tap.output_tokens / 1e6 * price_out
        total_in += tap.input_tokens
        total_out += tap.output_tokens
        total_cost += cost
        print(f"{name}: calls={tap.calls} input_tokens={tap.input_tokens} "
              f"output_tokens={tap.output_tokens} est_cost=${cost:.4f} | {outcome}")
    print(f"TOTAL: input_tokens={total_in} output_tokens={total_out} est_cost=${total_cost:.4f}")
    for p in cassettes.recorded:
        print(f"wrote {p.relative_to(BACKEND.parent)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
