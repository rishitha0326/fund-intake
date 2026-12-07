"""resolve_date: relative date phrases to {date_from, date_to}. Pure, no I/O.

The rules are written out in docs/chat.md; keep the two in step. Weeks run
Monday to Sunday. Every range is inclusive on both ends. Anything not listed
returns an error: the model is never allowed to work out a range itself.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9

SUPPORTED = [
    "today", "yesterday", "this week", "last week", "this month", "last month",
    "this quarter", "last quarter", "this year", "last year", "year to date (ytd)",
    "last N days (N from 1 to 366)", "Q1 2026 / 2026 Q1 / Q1 (this year)",
    "2026-03 / March 2026", "2026", "2026-03-15",
]


def _month_range(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _quarter_range(year: int, quarter: int) -> tuple[date, date]:
    start_month = 3 * (quarter - 1) + 1
    return date(year, start_month, 1), _month_range(year, start_month + 2)[1]


def _normalize(expression: str) -> str:
    s = (expression or "").strip().lower()
    s = re.sub(r"[\s,]+", " ", s)
    s = re.sub(r"^(in|during|for|over|from) (the )?", "", s)
    s = re.sub(r"^the ", "", s)
    return s.strip(" .?!")


def resolve(expression: str, today: date) -> tuple[date, date] | None:
    """(date_from, date_to) or None when the phrase is not one of the rules."""
    s = _normalize(expression)
    if s == "today":
        return today, today
    if s == "yesterday":
        d = today - timedelta(days=1)
        return d, d
    monday = today - timedelta(days=today.weekday())
    if s in ("this week", "current week"):
        return monday, monday + timedelta(days=6)
    if s in ("last week", "previous week"):
        start = monday - timedelta(days=7)
        return start, start + timedelta(days=6)
    if s in ("this month", "current month"):
        return _month_range(today.year, today.month)
    if s in ("last month", "previous month"):
        first = today.replace(day=1) - timedelta(days=1)
        return _month_range(first.year, first.month)
    quarter = (today.month - 1) // 3 + 1
    if s in ("this quarter", "current quarter"):
        return _quarter_range(today.year, quarter)
    if s in ("last quarter", "previous quarter"):
        y, q = (today.year, quarter - 1) if quarter > 1 else (today.year - 1, 4)
        return _quarter_range(y, q)
    if s in ("this year", "current year"):
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if s in ("last year", "previous year"):
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    if s in ("year to date", "ytd", "this year to date"):
        return date(today.year, 1, 1), today
    if m := re.fullmatch(r"(?:last|past) (\d{1,3}) days?", s):
        n = int(m.group(1))
        if 1 <= n <= 366:
            return today - timedelta(days=n - 1), today
        return None
    if m := re.fullmatch(r"q([1-4])(?: (\d{4}))?", s) or re.fullmatch(r"(\d{4}) q([1-4])", s):
        if s[0] == "q":
            q, y = int(m.group(1)), int(m.group(2) or today.year)
        else:
            y, q = int(m.group(1)), int(m.group(2))
        return _quarter_range(y, q)
    if m := re.fullmatch(r"(\d{4})-(\d{2})", s):
        y, mo = int(m.group(1)), int(m.group(2))
        return _month_range(y, mo) if 1 <= mo <= 12 else None
    if m := re.fullmatch(r"([a-z]+) (\d{4})", s):
        mo = MONTHS.get(m.group(1))
        return _month_range(int(m.group(2)), mo) if mo else None
    if re.fullmatch(r"\d{4}", s):
        y = int(s)
        return date(y, 1, 1), date(y, 12, 31)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        try:
            d = date.fromisoformat(s)
        except ValueError:
            return None
        return d, d
    return None
