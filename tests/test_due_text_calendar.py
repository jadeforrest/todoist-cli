"""What Python's own date and regex libraries guaranteed before the date reading moved to Swift.

The Swift calendar (Day.swift) and word splitting (Text.swift) are hand-written, so these compare
them with Python's across the whole range, not only the years test_due_edit.py uses.
"""

import calendar
from datetime import date, timedelta

import pytest
from hypothesis import given, strategies as st

from todoist_cli import planner
from todoist_cli.due_edit import DueEditError, occurrence_date, plan

SAT = date(2026, 12, 5)
WEEKDAYS = {"mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "weds": 2, "wednesday": 2,
            "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
            "sun": 6, "sunday": 6}
MONTHS = [name.lower() for names in (calendar.month_name, calendar.month_abbr) for name in names[1:]]


@given(st.dates(), st.dates())
def test_every_date_reads_back(day, today):
    assert occurrence_date(day.isoformat(), today) == day


@given(st.integers(0, 9999), st.integers(0, 13), st.integers(0, 32))
def test_only_real_days_are_read(year, month, day):
    try:
        expected = date(year, month, day)
    except ValueError:
        expected = None
    assert occurrence_date(f"{year:04}-{month:02}-{day:02}", SAT) == expected


@pytest.mark.parametrize("year", [1900, 2000, 2024, 2026, 2100, 2400])
def test_leap_day_only_in_leap_years(year):
    assert (occurrence_date(f"{year}-02-29", SAT) is not None) == calendar.isleap(year)


@given(st.dates(max_value=date(9990, 1, 1)), st.integers(0, 999))
def test_days_ahead_are_counted_as_python_counts_them(today, days):
    assert occurrence_date(f"in {days} days", today) == today + timedelta(days=days)


def test_a_day_past_the_last_year_is_not_read():
    assert occurrence_date("tomorrow", date.max) is None


@given(st.dates(max_value=date(9990, 1, 1)), st.sampled_from(sorted(WEEKDAYS)))
def test_every_weekday_name_is_the_right_day(today, name):
    ahead = (WEEKDAYS[name] - today.weekday()) % 7
    assert occurrence_date(name, today) == (today + timedelta(days=ahead) if ahead else None)


@pytest.mark.parametrize("index, name", list(enumerate(MONTHS)))
def test_every_month_name_is_the_right_month(index, name):
    assert occurrence_date(f"{name} 7 2030", SAT) == date(2030, index % 12 + 1, 7)


@pytest.mark.parametrize("text", ["2026--12-05", "2026-12-05-", "2026-12-5", "12026-12-05", "2026-12"])
def test_near_misses_of_an_iso_date(text):
    assert occurrence_date(text, SAT) is None


@pytest.mark.parametrize("rule", ["every last  day", "every last-day", "every last week", "every first day",
                                  "every last"])
def test_last_day_must_be_exactly_those_words(rule):
    assert planner.recurrence_writable(rule) is False


def test_punctuation_before_a_rule_is_skipped():
    assert planner.recurrence_writable("(every fri)") is True


def test_a_quote_in_the_text_is_quoted_readably():
    task = {"due": {"string": "every fri", "is_recurring": True}}
    with pytest.raises(DueEditError, match='which day "jo\'s day" means'):
        plan(task, "jo's day", SAT)
