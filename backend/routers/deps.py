"""Shared request dependencies.

reviewer_name: every write endpoint (POST, PATCH, PUT, DELETE) needs an
X-Reviewer header, 1 to 80 characters after trimming (Part 9; all write
endpoints since Part 15). scripts/check_write_endpoints.py fails if a write
route does not depend on it.
"""
from typing import Annotated

from fastapi import Depends, Header, HTTPException

MAX_REVIEWER_CHARS = 80


def reviewer_name(x_reviewer: str | None = Header(default=None)) -> str:
    name = (x_reviewer or "").strip()
    if not name:
        raise HTTPException(400, "X-Reviewer header is required")
    if len(name) > MAX_REVIEWER_CHARS:
        raise HTTPException(400, f"X-Reviewer must be at most {MAX_REVIEWER_CHARS} characters")
    return name


Reviewer = Annotated[str, Depends(reviewer_name)]
RequireReviewer = [Depends(reviewer_name)]  # for write endpoints that do not store the name
