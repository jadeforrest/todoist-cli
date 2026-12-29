"""Changing a task's due date from typed text without losing its recurrence.

Todoist's REST `due_string` replaces the whole due object, so typing "fri" on
an `every! 7 days` task silently turns it into a one-off task (see
docs/recurring-tasks.md). Here a date typed for a recurring task moves just
this occurrence, through the same Sync call a drag uses, and keeps the rule.
Text that is itself a rule, or clears the date, still goes to Todoist as
typed: that replacing the rule is what was asked for.

The logic is in Swift: DueEdit.swift and DueText.swift in
todone/Sources/TodoistEngine. These functions pass their arguments to it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from . import engine


class DueEditError(ValueError):
    """The typed date can't be applied without losing the task's recurrence."""


@dataclass(frozen=True)
class DueEdit:
    """What to write: either `due_string` as typed, or move this occurrence."""

    due_string: str | None = None
    move_to: date | None = None
    rule: str | None = None


def is_rule(text: str) -> bool:
    """Whether Todoist would read `text` as a recurrence ("every fri", "daily")."""
    return engine.call("due_text.is_rule", {"text": text})


def is_no_date(text: str) -> bool:
    return engine.call("due_text.is_no_date", {"text": text})


def occurrence_date(text: str, today: date) -> date | None:
    """The single day `text` names ("fri", "Dec 5", "in 2 weeks"), or None if it can't be read as one."""
    return _date(engine.call("due_text.occurrence", {"text": text, "today": today.isoformat()}))


def plan(task: dict, text: str, today: date) -> DueEdit:
    """How to apply the typed due `text` to `task` without dropping its rule.

    Raises DueEditError when the task is recurring and the text names a date
    that can't be written while keeping the rule.
    """
    due = task.get("due") or {}
    try:
        edit = engine.call("due_edit.plan", {
            "is_recurring": bool(due.get("is_recurring")), "rule": due.get("string") or "",
            "has_time": bool(due.get("datetime")), "text": text, "today": today.isoformat(),
        })
    except engine.EngineRefusal as refusal:
        raise DueEditError(str(refusal)) from None
    return DueEdit(due_string=edit.get("due_string"), move_to=_date(edit.get("move_to")), rule=edit.get("rule"))


def _date(iso: str | None) -> date | None:
    return date.fromisoformat(iso) if iso else None


def apply_move(client, task_id: str, edit: DueEdit) -> None:
    """Write the occurrence move `plan` chose, if it chose one."""
    if edit.move_to is not None:
        client.reschedule_recurring(task_id, edit.move_to.isoformat(), edit.rule)
