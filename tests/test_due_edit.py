"""Typed due dates on recurring tasks: move the occurrence, keep the rule."""

from datetime import date, timedelta
from unittest.mock import MagicMock

import pytest
from hypothesis import given, strategies as st

from todoist_cli import due_edit
from todoist_cli.due_edit import DueEdit, DueEditError, occurrence_date, plan

SAT = date(2026, 12, 5)
WEEKLY = {"id": "k", "content": "Kate - reminder/plan 5m",
          "due": {"date": "2026-12-03", "string": "every! 7 days", "is_recurring": True}}
dates = st.dates(min_value=date(2000, 1, 1), max_value=date(2098, 12, 31))
MONTH_ABBR = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def recurring(rule: str, **due) -> dict:
    return {"id": "r", "due": {"date": "2026-12-03", "string": rule, "is_recurring": True, **due}}


class TestOccurrenceDate:
    @pytest.mark.parametrize("text, expected", [
        ("today", SAT), ("Tod", SAT), ("tomorrow", date(2026, 12, 6)), (" tom ", date(2026, 12, 6)),
        ("mon", date(2026, 12, 7)), ("Friday", date(2026, 12, 11)), ("sun", date(2026, 12, 6)),
        ("thurs", date(2026, 12, 10)), ("weds", date(2026, 12, 9)), ("tues", date(2026, 12, 8)),
        ("2026-12-09", date(2026, 12, 9)),
        ("in 3 days", date(2026, 12, 8)), ("in 1 day", date(2026, 12, 6)),
        ("in 2 weeks", date(2026, 12, 19)), ("in 1 week", date(2026, 12, 12)),
        ("Dec 9", date(2026, 12, 9)), ("dec. 9th", date(2026, 12, 9)), ("December 5", SAT),
        ("Dec 4", date(2027, 12, 4)), ("jan 2", date(2027, 1, 2)), ("Sept 1", date(2027, 9, 1)),
        ("9 Dec", date(2026, 12, 9)), ("1st march 2027", date(2027, 3, 1)),
        ("Dec 9, 2028", date(2028, 12, 9)), ("may 1", date(2027, 5, 1)),
    ])
    def test_reads(self, text, expected):
        assert occurrence_date(text, SAT) == expected

    @pytest.mark.parametrize("text", [
        "sat",  # today's own weekday: ambiguous
        "next fri", "this fri", "12/9", "fri 3pm", "Dec 9 at 3pm", "someday", "", "  ",
        "Feb 30", "2026-02-30", "2026-13-01", "30 feb 2027", "in 3 months", "dec", "monday-ish",
    ])
    def test_refuses_what_it_cant_read(self, text):
        assert occurrence_date(text, SAT) is None

    def test_feb_29_without_a_year_waits_for_a_leap_year(self):
        assert occurrence_date("feb 29", date(2026, 3, 1)) is None
        assert occurrence_date("feb 29", date(2027, 3, 1)) == date(2028, 2, 29)

    @given(dates)
    def test_iso_round_trips(self, d):
        assert occurrence_date(d.isoformat(), SAT) == d

    @given(dates, dates)
    def test_month_day_year_round_trips(self, d, today):
        assert occurrence_date(f"{MONTH_ABBR[d.month - 1]} {d.day} {d.year}", today) == d
        assert occurrence_date(f"{d.day} {MONTH_ABBR[d.month - 1]} {d.year}", today) == d

    @given(dates, st.integers(0, 6))
    def test_weekday_is_the_next_one_after_today(self, today, wd):
        got = occurrence_date(["mon", "tue", "wed", "thu", "fri", "sat", "sun"][wd], today)
        if wd == today.weekday():
            assert got is None
        else:
            assert got.weekday() == wd and timedelta(days=1) <= got - today <= timedelta(days=6)

    @given(dates, dates)
    def test_month_day_without_year_is_next_on_or_after_today(self, d, today):
        got = occurrence_date(f"{MONTH_ABBR[d.month - 1]} {d.day}", today)
        if got is None:
            # Only Feb 29 in a stretch with no leap day within a year can miss.
            assert (d.month, d.day) == (2, 29)
            return
        assert (got.month, got.day) == (d.month, d.day)
        # This year's if still ahead, else next year's: Feb 29 can be over 366 days
        # away (2003-01-01 -> 2004-02-29), so bound by year, not by a day count.
        assert today <= got and got.year in (today.year, today.year + 1)
        if got.year == today.year + 1 and (d.month, d.day) != (2, 29):
            assert got < today + timedelta(days=366)

    def test_feb_29_without_year_reaches_into_next_leap_year(self):
        assert occurrence_date("Feb 29", date(2003, 1, 1)) == date(2004, 2, 29)

    @given(st.text(max_size=40), dates)
    def test_any_text_gives_a_date_or_none(self, text, today):
        got = occurrence_date(text, today)
        assert got is None or isinstance(got, date)


class TestRuleWords:
    @pytest.mark.parametrize("text", ["every fri", "Every! 7 days", "daily", "weekly on mon",
                                      "each month", "fri every week", "every"])
    def test_rules(self, text):
        assert due_edit.is_rule(text)

    @pytest.mark.parametrize("text", ["fri", "Dec 5", "everyday-ish", "dailyish", "eachother"])
    def test_not_rules(self, text):
        assert not due_edit.is_rule(text)

    @pytest.mark.parametrize("text", ["no date", "No due date", "  no   date "])
    def test_no_date(self, text):
        assert due_edit.is_no_date(text)


class TestPlan:
    def test_one_off_task_passes_text_through(self):
        task = {"due": {"date": "2026-12-03", "string": "Dec 3", "is_recurring": False}}
        assert plan(task, "fri", SAT) == DueEdit(due_string="fri")

    def test_undated_task_passes_text_through(self):
        assert plan({"id": "x"}, "whenever", SAT) == DueEdit(due_string="whenever")

    def test_recurring_date_moves_occurrence_and_keeps_rule(self):
        assert plan(WEEKLY, "Dec 7", SAT) == DueEdit(move_to=date(2026, 12, 7), rule="every! 7 days")

    @pytest.mark.parametrize("text", ["every! 14 days", "daily", "no date"])
    def test_new_rule_or_clearing_passes_through(self, text):
        assert plan(WEEKLY, text, SAT) == DueEdit(due_string=text)

    def test_drifting_rule_refused(self):
        with pytest.raises(DueEditError, match="shift the whole series"):
            plan(recurring("every 3 days"), "mon", SAT)

    def test_missing_rule_refused(self):
        with pytest.raises(DueEditError, match="shift the whole series"):
            plan(recurring(""), "mon", SAT)

    def test_timed_rule_refused(self):
        with pytest.raises(DueEditError, match="time of day"):
            plan(recurring("every! 7 days at 9am", datetime="2026-12-03T09:00:00"), "mon", SAT)

    def test_unreadable_date_refused(self):
        with pytest.raises(DueEditError, match=r"can't tell which day 'next fri' means.*'every! 7 days'"):
            plan(WEEKLY, " next fri ", SAT)

    def test_past_date_refused(self):
        with pytest.raises(DueEditError, match="into the past"):
            plan(WEEKLY, "2026-12-04", SAT)

    def test_today_allowed(self):
        assert plan(WEEKLY, "today", SAT).move_to == SAT

    @given(st.text(max_size=30), dates)
    def test_recurring_rule_never_silently_replaced_by_a_date(self, text, today):
        """The bug this module exists for: whatever is typed, a recurring task
        either keeps its rule, gets a new rule, is cleared on purpose, or the
        edit is refused."""
        try:
            edit = plan(WEEKLY, text, today)
        except DueEditError:
            return
        if edit.due_string is not None:
            assert due_edit.is_rule(text) or due_edit.is_no_date(text)
        else:
            assert edit.rule == "every! 7 days" and edit.move_to >= today


class TestRefusalMessages:
    """The full wording, since it's what tells the user what to type instead."""

    def test_missing_rule_names_it_empty(self):
        with pytest.raises(DueEditError) as exc:
            plan(recurring(""), "mon", SAT)
        assert str(exc.value) == "moving one occurrence of '' would shift the whole series"

    def test_timed(self):
        with pytest.raises(DueEditError) as exc:
            plan(recurring("every! 7 days at 9am", datetime="2026-12-03T09:00:00"), "mon", SAT)
        assert str(exc.value) == ("'every! 7 days at 9am' has a time of day, which moving it to another day"
                                  " would drop; edit the rule instead (type one starting with 'every')")

    def test_unreadable(self):
        with pytest.raises(DueEditError) as exc:
            plan(WEEKLY, "next fri", SAT)
        assert str(exc.value) == ("can't tell which day 'next fri' means without dropping the rule"
                                  " 'every! 7 days'; type a date like 'Dec 5', 'fri' or 2026-12-05,"
                                  " or a new rule starting with 'every'")

    def test_past(self):
        with pytest.raises(DueEditError) as exc:
            plan(WEEKLY, "2026-12-04", SAT)
        assert str(exc.value) == "can't move a task into the past"


class TestApplyMove:
    def test_move_writes_through_sync(self):
        client = MagicMock()
        due_edit.apply_move(client, "k", DueEdit(move_to=date(2026, 12, 7), rule="every! 7 days"))
        client.reschedule_recurring.assert_called_once_with("k", "2026-12-07", "every! 7 days")

    def test_pass_through_writes_nothing(self):
        client = MagicMock()
        due_edit.apply_move(client, "k", DueEdit(due_string="fri"))
        due_edit.apply_move(client, "k", DueEdit())
        client.reschedule_recurring.assert_not_called()
