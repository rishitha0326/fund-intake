"""Checks an upload is a readable PDF before anything is stored or recorded."""
import io
import logging

from pypdf import PdfReader

import config

PDF_MAGIC = b"%PDF-"


class ValidationError(ValueError):
    """The upload is not an acceptable PDF. str(error) is the user-facing reason."""


def validate_pdf(file_bytes: bytes) -> int:
    """Return the page count, or raise ValidationError."""
    if not file_bytes:
        raise ValidationError("The file is empty.")
    if len(file_bytes) > config.MAX_UPLOAD_BYTES:
        limit_mb = config.MAX_UPLOAD_BYTES // (1024 * 1024)
        raise ValidationError(f"The file is larger than the {limit_mb} MB limit.")
    if not file_bytes.startswith(PDF_MAGIC):
        raise ValidationError("The file is not a PDF (it does not start with %PDF-).")

    # pypdf logs recovery warnings for broken files; we report the failure ourselves.
    pypdf_logger = logging.getLogger("pypdf")
    previous = pypdf_logger.level
    pypdf_logger.setLevel(logging.ERROR)
    try:
        page_count = len(PdfReader(io.BytesIO(file_bytes)).pages)
    except Exception as e:  # pypdf raises several exception types for corrupt files
        raise ValidationError(f"The PDF could not be read: {e}") from e
    finally:
        pypdf_logger.setLevel(previous)

    if page_count == 0:
        raise ValidationError("The PDF has no pages.")
    return page_count
