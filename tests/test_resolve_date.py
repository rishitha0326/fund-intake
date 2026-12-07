"""Part 13 resolve_date (tests 8-11 and the other rules in docs/chat.md)."""
from datetime import date

import pytest

from agent.tools import call

WED = date(2026, 12, 9)


def rd(expression, today=WED):
    return call("resolve_date", None, today, expression=expression)


def test_8_last_week_is_previous_monday_to_sunday():
    r = rd("last week")
    assert (r["date_from"], r["date_to"]) == ("2026-11-30", "2026-12-06")
    # On a Monday and on a Sunday the rule is the same: the full week before this one.
    assert (rd("last week", date(2026, 12, 7))["date_from"], rd("last week", date(2026, 12, 13))["date_to"]) == (
        "2026-11-30", "2026-12-06")


def test_9_last_month_is_the_previous_calendar_month():
    assert (rd("last month")["date_from"], rd("last month")["date_to"]) == ("2026-11-01", "2026-11-30")
    r = rd("last month", date(2026, 1, 15))
    assert (r["date_from"], r["date_to"]) == ("2025-12-01", "2025-12-31")
    r = rd("last month", date(2024, 3, 31))
    assert (r["date_from"], r["date_to"]) == ("2024-02-01", "2024-02-29")


def test_10_q1_2026():
    for phrase in ("Q1 2026", "q1 2026", "2026 Q1", "in Q1 2026"):
        r = rd(phrase)
        assert (r["date_from"], r["date_to"]) == ("2026-01-01", "2026-03-31"), phrase


def test_11_unknown_expression_is_an_error():
    for phrase in ("sometime soon", "the other day", "past week", "last 0 days", "2026-13"):
        r = rd(phrase)
        assert r["error"] == "unknown_expression", phrase
        assert "date_from" not in r


@pytest.mark.parametrize("phrase, expected", [
    ("today", ("2026-12-09", "2026-12-09")),
    ("yesterday", ("2026-12-08", "2026-12-08")),
    ("this week", ("2026-12-07", "2026-12-13")),
    ("this month", ("2026-12-01", "2026-12-31")),
    ("this quarter", ("2026-10-01", "2026-12-31")),
    ("last quarter", ("2026-07-01", "2026-09-30")),
    ("this year", ("2026-01-01", "2026-12-31")),
    ("last year", ("2025-01-01", "2025-12-31")),
    ("ytd", ("2026-01-01", "2026-12-09")),
    ("last 7 days", ("2026-12-03", "2026-12-09")),
    ("Q3", ("2026-07-01", "2026-09-30")),
    ("2026-03", ("2026-03-01", "2026-03-31")),
    ("March 2026", ("2026-03-01", "2026-03-31")),
    ("Sept 2025", ("2025-09-01", "2025-09-30")),
    ("2025", ("2025-01-01", "2025-12-31")),
    ("2026-02-14", ("2026-02-14", "2026-02-14")),
])
def test_other_rules(phrase, expected):
    r = rd(phrase)
    assert (r["date_from"], r["date_to"]) == expected


def test_uses_today_override_through_the_api_date(monkeypatch):
    import config
    from routers.chat import _today

    monkeypatch.setattr(config, "TODAY_OVERRIDE", date(2026, 11, 18))
    assert _today() == date(2026, 11, 18)
