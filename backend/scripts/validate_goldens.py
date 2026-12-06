"""Run Part 6 validation on each golden fixture's replayed extraction. No API calls.

    cd backend && python scripts/validate_goldens.py [--today YYYY-MM-DD]

Each golden PDF is extracted with the replay cassette client (the stored model
output), converted with flatten_for_validation and validated with the PDF's
real page count. Prints every finding; exits 1 if any golden has an error.
"""
import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "tests")]

import config  # noqa: E402
from extraction_text import extract_pages  # noqa: E402
from extractor import extract_document, get_extraction_client  # noqa: E402
from fixtures import GOLDEN_FIXTURES  # noqa: E402
from parse_extraction import flatten_for_validation  # noqa: E402
from validation import resolve_today, validate_extraction  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--today", type=date.fromisoformat, default=None)
    args = parser.parse_args()
    today = resolve_today(config, args.today)
    print(f"today = {today.isoformat()}, confidence threshold = {config.FIELD_CONFIDENCE_THRESHOLD}")
    any_errors = False
    client = get_extraction_client("replay")
    with tempfile.TemporaryDirectory() as tmp:
        for name in sorted(GOLDEN_FIXTURES):
            pdf, expected = GOLDEN_FIXTURES[name]()
            path = Path(tmp) / f"{name}.pdf"
            path.write_bytes(pdf)
            pages = extract_pages(path)
            result = extract_document(expected["doc_type"], pages, pdf, client)
            raw = json.loads(result.extraction.model_dump_json())
            report = validate_extraction(expected["doc_type"], flatten_for_validation(raw), len(pages), config, today)
            errors = [f for f in report.findings if f.severity.value == "error"]
            warnings = [f for f in report.findings if f.severity.value == "warning"]
            any_errors |= bool(errors)
            print(f"\n{name} ({expected['doc_type']}, {len(pages)} pages): "
                  f"{len(errors)} error(s), {len(warnings)} warning(s)")
            for f in report.findings:
                print(f"  {f.severity.value:7} {f.code:30} {f.field}: {f.message}")
    return 1 if any_errors else 0


if __name__ == "__main__":
    sys.exit(main())
