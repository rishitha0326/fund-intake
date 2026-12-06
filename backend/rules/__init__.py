"""Validation rules (Part 6): common.py for shared checks, one module per document type.

Each module exposes run(extraction, config) -> list[Finding] and a CODES dict of
{code: Severity}. docs/validation_rules.md documents every code.
"""
