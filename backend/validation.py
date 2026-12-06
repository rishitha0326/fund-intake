"""Deterministic validation of an extracted document (Part 6).

The model extracts; this code checks. Rules never call a model, never raise for
bad data (they return Findings), and never stop early. They raise only for
programming errors such as an unknown document type.

Input shape: the dict parse_extraction.flatten_for_validation produces, i.e. the
flatten_for_storage shape (money as *_cents ints, dates as date objects,
line_items with amount_cents/page/confidence) plus a "field_meta" dict of
{field_name: {"confidence": float, "page": int | None}}. Values that could not
be converted are kept raw (a date string that is not ISO, a money value that is
not a whole number of cents) so the rules can report them.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from datetime import date
from enum import Enum
from typing import Any


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True)
class Finding:
    code: str  # snake_case rule code, also the alert type
    severity: Severity
    field: str | None  # extraction field name, e.g. "total_called_amount" or "line_items[1].amount"
    message: str

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity.value, "field": self.field, "message": self.message}

    @classmethod
    def from_dict(cls, d: dict) -> Finding:
        return cls(code=d["code"], severity=Severity(d["severity"]), field=d.get("field"), message=d["message"])


@dataclass
class ValidationReport:
    findings: list[Finding] = dc_field(default_factory=list)

    @property
    def has_errors(self) -> bool:
        return any(f.severity is Severity.ERROR for f in self.findings)

    @property
    def needs_review(self) -> bool:
        return bool(self.findings)  # any error or any warning

    def codes(self) -> list[str]:
        return [f.code for f in self.findings]

    def to_dict(self) -> dict:
        return {
            "findings": [f.to_dict() for f in self.findings],
            "has_errors": self.has_errors,
            "needs_review": self.needs_review,
        }

    @classmethod
    def from_dict(cls, d: dict) -> ValidationReport:
        return cls(findings=[Finding.from_dict(f) for f in d["findings"]])


@dataclass(frozen=True)
class RuleConfig:
    """What every rule may read besides the extraction itself."""

    doc_type: str
    page_count: int | None
    today: date
    field_confidence_threshold: float


def _rule_modules() -> dict:
    # Imported here: the rule modules import Finding and Severity from this module.
    from rules import capital_call, distribution, statement

    return {
        "capital_call": capital_call,
        "distribution": distribution,
        "capital_account_statement": statement,
    }


def all_codes() -> dict[str, Severity]:
    """Every rule code and its severity. The alert types validation may write."""
    from rules import common

    codes = dict(common.CODES)
    for module in _rule_modules().values():
        codes.update(module.CODES)
    return codes


def resolve_today(config: Any, today: date | None = None) -> date:
    """Explicit argument, then config.TODAY_OVERRIDE, then the real date."""
    if today is not None:
        return today
    override = getattr(config, "TODAY_OVERRIDE", None)
    if override is not None:
        return override if isinstance(override, date) else date.fromisoformat(override)
    return date.today()


def validate_extraction(doc_type: str, extraction: dict, page_count: int | None,
                        config: Any = None, today: date | None = None) -> ValidationReport:
    """Run the shared checks, then the type-specific checks, and collect every finding."""
    from rules import common

    if config is None:
        import config as app_config

        config = app_config
    modules = _rule_modules()
    if doc_type not in modules:
        raise ValueError(f"no validation rules for document type {doc_type!r}")
    rule_config = RuleConfig(
        doc_type=doc_type,
        page_count=page_count,
        today=resolve_today(config, today),
        field_confidence_threshold=float(config.FIELD_CONFIDENCE_THRESHOLD),
    )
    findings = list(common.run(extraction, rule_config))
    findings.extend(modules[doc_type].run(extraction, rule_config))
    return ValidationReport(findings)
