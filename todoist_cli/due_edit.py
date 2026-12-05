"""Changing a task's due date from typed text without losing its recurrence.

Todoist's REST `due_string` replaces the whole due object, so typing "fri" on
an `every! 7 days` task silently turns it into a one-off task (see
docs/recurring-tasks.md). Here a date typed for a recurring task moves just
this occurrence, through the same Sync call a drag uses, and keeps the rule.
Text that is itself a rule, or clears the date, still goes to Todoist as
typed: that replacing the rule is what was asked for.

Only dates this module can read are accepted for a recurring task. Anything
else is refused rather than handed to Todoist's parser, because the only way
to get Todoist to read it would drop the rule.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from . import planner


class DueEditError(ValueError):
    """The typed date can't be applied without losing the task's recurrence."""


@dataclass(frozen=True)
class DueEdit:
    """What to write: either `due_string` as typed, or move this occurrence."""

    due_string: str | None = None
    move_to: date | None = None
    rule: str | None = None


# Words that make Todoist read the text as a recurrence, not a single date.
_RULE_WORD_RE = re.compile(
    r"(?<!\w)(every!?|each|daily|weekly|monthly|yearly|annually|biweekly|quarterly)(?!\w)",
    re.IGNORECASE,
)
_NO_DATE_RE = re.compile(r"^\s*no\s+(due\s+)?date\s*$", re.IGNORECASE)

_WEEKDAYS = {
    "mon": 0, "monday": 0,
    "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "weds": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3,
    "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
_MONTH_NAMES = (
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
    ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
    ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
)
_MONTHS = {name: number for number, names in enumerate(_MONTH_NAMES, start=1) for name in names}
_RELATIVE = {"today": 0, "tod": 0, "tomorrow": 1, "tom": 1}

_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_MONTH_DAY_RE = re.compile(rf"^({_MONTH})\.? {_DAY}(?: (\d{{4}}))?$")
_DAY_MONTH_RE = re.compile(rf"^{_DAY} ({_MONTH})\.?(?: (\d{{4}}))?$")
_IN_RE = re.compile(r"^in (\d{1,3}) (day|days|week|weeks)$")
_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_rule(text: str) -> bool:
    """Whether Todoist would read `text` as a recurrence ("every fri", "daily")."""
    return bool(_RULE_WORD_RE.search(text))


def is_no_date(text: str) -> bool:
    return bool(_NO_DATE_RE.match(text))


def occurrence_date(text: str, today: date) -> date | None:
    """The single day `text` names, or None if it isn't one of the forms read here.

    Read: today/tod, tomorrow/tom, a weekday name (the next one after today),
    "in N days|weeks", 2026-12-05, "Dec 5", "5 Dec", either with a year. A
    month and day without a year is the next one on or after today. Not read
    (None): "next fri", 12/5 (its order depends on a Todoist setting), times,
    and a weekday that is today (Todoist and people disagree on which day
    that means).
    """
    t = " ".join(text.lower().replace(",", " ").split())
    if t in _RELATIVE:
        return today + timedelta(days=_RELATIVE[t])
    if t in _WEEKDAYS:
        ahead = (_WEEKDAYS[t] - today.weekday()) % 7
        return today + timedelta(days=ahead) if ahead else None
    if _ISO_RE.match(t):
        return _safe_date(int(t[:4]), int(t[5:7]), int(t[8:]))
    m = _IN_RE.match(t)
    if m:
        n = int(m.group(1))
        return today + timedelta(days=n * 7 if m.group(2).startswith("week") else n)
    m = _MONTH_DAY_RE.match(t)
    if m:
        return _month_day(_MONTHS[m.group(1)], int(m.group(2)), m.group(3), today)
    m = _DAY_MONTH_RE.match(t)
    if m:
        return _month_day(_MONTHS[m.group(2)], int(m.group(1)), m.group(3), today)
    return None


def _month_day(month: int, day: int, year: str | None, today: date) -> date | None:
    if year is not None:
        return _safe_date(int(year), month, day)
    this_year = _safe_date(today.year, month, day)
    if this_year is not None and this_year >= today:
        return this_year
    return _safe_date(today.year + 1, month, day)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def plan(task: dict, text: str, today: date) -> DueEdit:
    """How to apply the typed due `text` to `task` without dropping its rule.

    Raises DueEditError when the task is recurring and the text names a date
    that can't be written while keeping the rule.
    """
    due = task.get("due") or {}
    if not due.get("is_recurring") or is_rule(text) or is_no_date(text):
        return DueEdit(due_string=text)
    rule = due.get("string") or ""
    if due.get("datetime"):
        raise DueEditError(
            f"{rule!r} has a time of day, which moving it to another day would drop;"
            " edit the rule instead (type one starting with 'every')"
        )
    if not planner.recurrence_writable(rule):
        raise DueEditError(f"moving one occurrence of {rule!r} would shift the whole series")
    target = occurrence_date(text, today)
    if target is None:
        raise DueEditError(
            f"can't tell which day {text.strip()!r} means without dropping the rule {rule!r};"
            " type a date like 'Dec 5', 'fri' or 2026-12-05, or a new rule starting with 'every'"
        )
    if target < today:
        raise DueEditError("can't move a task into the past")
    return DueEdit(move_to=target, rule=rule)


def apply_move(client, task_id: str, edit: DueEdit) -> None:
    """Write the occurrence move `plan` chose, if it chose one."""
    if edit.move_to is not None:
        client.reschedule_recurring(task_id, edit.move_to.isoformat(), edit.rule)
