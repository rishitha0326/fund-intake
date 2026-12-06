import pytest

import config
from uploads import ValidationError, validate_pdf


def test_rejects_empty():
    with pytest.raises(ValidationError, match="empty"):
        validate_pdf(b"")


def test_rejects_non_pdf_magic():
    with pytest.raises(ValidationError, match="not a PDF"):
        validate_pdf(b"PK\x03\x04 this is a zip")


def test_rejects_over_size_limit(monkeypatch):
    monkeypatch.setattr(config, "MAX_UPLOAD_BYTES", 100)
    with pytest.raises(ValidationError, match="larger than"):
        validate_pdf(b"%PDF-" + b"x" * 200)


def test_default_limit_is_25_mb():
    assert config.MAX_UPLOAD_BYTES == 25 * 1024 * 1024


def test_rejects_unreadable_pdf():
    with pytest.raises(ValidationError, match="could not be read"):
        validate_pdf(b"%PDF-1.4\nthis is not really a pdf\n")


def test_accepts_valid_pdf_and_counts_pages(make_pdf):
    assert validate_pdf(make_pdf(pages=1)) == 1
    assert validate_pdf(make_pdf(pages=3)) == 3
