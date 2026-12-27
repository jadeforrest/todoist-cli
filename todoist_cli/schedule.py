"""Today's tasks as temporary free-time calendar events: placing them and cleaning them up.

The decisions (which tasks, where each goes, which events may be deleted) are
pure functions. The few functions that act take the calendar and the Todoist
client as arguments; the `gog` calls themselves live in tracker.GogEvents.

The rule everything here keeps: an event is ours only if it carries this
feature's marker as a private extended property. `marked_event` is the one place
that decides it, and only a `MarkedEvent` it returned can reach a delete.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Callable, Protocol

from . import planner, tracker
from .client import TodoistAPIError, TodoistNetworkError

Interval = tuple[datetime, datetime]

MARKER_KEY, MARKER_VALUE = "todone_schedule", "1"
TASK_KEY = "todone_task_id"
DAY_KEY = "todone_date"
DUE_KEY = "todone_due"
MARKER_FILTER = f"{MARKER_KEY}={MARKER_VALUE}"

# How far back cleanup looks for events left behind while Todone wasn't running.
CLEANUP_DAYS = 30


class Calendar(Protocol):
    """The calendar these events live on. Every method raises RuntimeError on failure."""

    def list(self, private_prop: str, start: datetime, end: datetime) -> list[dict]:
        """Raw Google events overlapping [start, end) that have the private property `key=value`."""

    def create(self, summary: str, start: datetime, end: datetime, description: str,
               private_props: dict[str, str]) -> str | None:
        """Create a free event; its id, or None when the calendar didn't say."""

    def delete(self, event_id: str) -> None:
        """Delete one event; one that is already gone counts as success."""


# ---------------------------------------------------------------------------
# Reading tasks and events
# ---------------------------------------------------------------------------


def due_value(task: dict) -> str:
    """The task's due date as Todoist wrote it, time included; "" without one.

    API v1 puts a time of day in `date`; older payloads had a separate `datetime`.
    """
    due = task.get("due") or {}
    return due.get("datetime") or due.get("date") or ""


def due_time(task: dict, tz: tzinfo) -> datetime | None:
    """When a task with a time of day is due, in `tz`; None for a date-only or undated one.
    A floating time (no Z or offset) is wall-clock time in `tz`."""
    value = due_value(task)
    if "T" not in value:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(tz)


@dataclass(frozen=True)
class MarkedEvent:
    """A calendar event this feature created, read back."""

    id: str
    task_id: str
    day: str
    due: str
    start: datetime
    end: datetime


def marked_event(raw: dict, tz: tzinfo) -> MarkedEvent | None:
    """`raw` as one of our events, or None if it isn't certainly one (so it's left alone).

    A repeating event is refused even with the marker: we never create those, so
    someone has made it their own. So is one missing anything we always write.
    """
    props = (raw.get("extendedProperties") or {}).get("private") or {}
    if props.get(MARKER_KEY) != MARKER_VALUE:
        return None
    if raw.get("status") == "cancelled" or raw.get("recurrence") or raw.get("recurringEventId"):
        return None
    fields = (raw.get("id"), props.get(TASK_KEY), props.get(DAY_KEY), props.get(DUE_KEY))
    start, end = _event_time(raw.get("start"), tz), _event_time(raw.get("end"), tz)
    if not all(fields) or start is None or end is None:
        return None
    return MarkedEvent(*fields, start, end)


def _event_time(value: dict | None, tz: tzinfo) -> datetime | None:
    """A Google start or end: `dateTime`, or `date` (midnight) once someone made it all-day."""
    text = (value or {}).get("dateTime") or (value or {}).get("date")
    try:
        parsed = datetime.fromisoformat(text or "")
    except ValueError:
        return None
    return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed


def event_props(task_id: str, day: date, due: str) -> dict[str, str]:
    """The private properties that make an event ours."""
    return {MARKER_KEY: MARKER_VALUE, TASK_KEY: task_id, DAY_KEY: day.isoformat(), DUE_KEY: due}


# ---------------------------------------------------------------------------
# Placing today's tasks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Placement:
    task_id: str
    title: str
    due: str
    start: datetime
    end: datetime


@dataclass(frozen=True)
class Unplaced:
    task_id: str
    title: str
    reason: str


def todays_items(items: list[planner.Item], today: date) -> list[planner.Item]:
    """What Todone's Today view shows: due today or overdue."""
    return [i for i in items if i.due_date is not None and i.due_date <= today]


def work_window(config: planner.PlanConfig, now: datetime) -> Interval | None:
    """What's left of today's working hours, from the next whole minute; None on a day without any."""
    today = now.astimezone(config.timezone).date()
    hours = config.working_hours.get(today.weekday())
    if hours is None or planner.is_weekend(today) or today in config.days_off:
        return None
    start, end = (_utc(datetime.combine(today, t, config.timezone)) for t in hours)
    return max(start, _next_minute(now)), end


def first_gap(window: Interval, busy: list[Interval], length: timedelta) -> datetime | None:
    """The earliest start in `window` of an unbroken free stretch of `length`, or None."""
    cursor, end = window
    for busy_start, busy_end in planner.merge_busy(busy, cursor, end):
        if busy_start - cursor >= length:
            return cursor
        cursor = busy_end
    return cursor if end - cursor >= length else None


def plan_today(
    items: list[planner.Item],
    tasks: dict[str, dict],
    busy: list[Interval],
    existing: list[MarkedEvent],
    config: planner.PlanConfig,
    now: datetime,
) -> tuple[list[Placement], list[Unplaced]]:
    """Give each of today's tasks a time.

    A task due today at a set time gets that time, busy or not. Every other one,
    overdue included, gets the first free block long enough for it, highest
    priority first. `existing` events count as busy, and their tasks aren't
    placed again. Tasks sized at 0 minutes (their subtasks carry the work) are skipped.
    """
    today = now.astimezone(config.timezone).date()
    done = {e.task_id for e in existing if e.day == today.isoformat() and e.end > now}
    pending = [i for i in todays_items(items, today) if i.minutes > 0 and i.id not in done]
    placed, unplaced, untimed = _place_timed(pending, tasks, now, config.timezone)
    taken = busy + [(e.start, e.end) for e in existing] + [(p.start, p.end) for p in placed]
    more, no_room = _place_untimed(untimed, tasks, taken, config, now)
    return placed + more, unplaced + no_room


def _place_timed(
    items: list[planner.Item], tasks: dict[str, dict], now: datetime, tz: tzinfo
) -> tuple[list[Placement], list[Unplaced], list[planner.Item]]:
    """Tasks due at a set time today, at that time; and the items left to find a time for."""
    today = now.astimezone(tz).date()
    placed: list[Placement] = []
    unplaced: list[Unplaced] = []
    untimed: list[planner.Item] = []
    for item in items:
        at = due_time(tasks[item.id], tz)
        if at is None or at.date() < today:
            untimed.append(item)
        elif at.date() > today:
            # A UTC due time can fall on tomorrow here though its date reads as today.
            unplaced.append(Unplaced(item.id, item.content, "it's due after today"))
        elif _utc(at) + timedelta(minutes=item.minutes) <= now:
            unplaced.append(Unplaced(item.id, item.content, "its time has passed"))
        else:
            placed.append(_placement(item, tasks[item.id], at, tz))
    return placed, unplaced, untimed


def _place_untimed(
    items: list[planner.Item], tasks: dict[str, dict], taken: list[Interval], config: planner.PlanConfig, now: datetime
) -> tuple[list[Placement], list[Unplaced]]:
    """One free block each, highest priority first, then longest overdue."""
    window = work_window(config, now)
    busy = [(_utc(start), _utc(end)) for start, end in taken]
    placed: list[Placement] = []
    unplaced: list[Unplaced] = []
    for item in sorted(items, key=lambda i: (i.priority, i.due_date, i.content.lower(), i.id)):
        length = timedelta(minutes=item.minutes)
        start = first_gap(window, busy, length) if window else None
        if start is None:
            unplaced.append(Unplaced(item.id, item.content, _no_room(window, item.minutes)))
        else:
            busy.append((start, start + length))
            placed.append(_placement(item, tasks[item.id], start, config.timezone))
    return placed, unplaced


def _placement(item: planner.Item, task: dict, start: datetime, tz: tzinfo) -> Placement:
    # The end is worked out in UTC, so a block across a clock change keeps its length.
    end = _utc(start) + timedelta(minutes=item.minutes)
    return Placement(item.id, item.content, due_value(task), start.astimezone(tz), end.astimezone(tz))


def _no_room(window: Interval | None, minutes: int) -> str:
    if window is None:
        return "today has no working hours"
    if window[0] >= window[1]:
        return "today's working hours are over"
    return f"no free {planner.format_minutes(minutes)} block left today"


def _utc(moment: datetime) -> datetime:
    # Python compares and subtracts two times in the same zone by wall clock,
    # which is off by an hour across a clock change; UTC has none.
    return moment.astimezone(timezone.utc)


def _next_minute(now: datetime) -> datetime:
    whole = _utc(now).replace(second=0, microsecond=0)
    return whole if whole == now else whole + timedelta(minutes=1)


# ---------------------------------------------------------------------------
# Deciding what to delete
# ---------------------------------------------------------------------------


def is_stale(event: MarkedEvent, task: dict | None, now: datetime) -> bool:
    """Whether to delete `event`. `task` is its freshly fetched task, or None when
    that lookup failed, which confirms nothing.

    A changed due date covers a reschedule and a completed recurring task, which
    moves to its next date rather than closing. It's compared with the due date
    the task had when scheduled, not with the event's day: an overdue task's never match.
    """
    if event.end <= now:
        return True
    if task is None or task.get("id") != event.task_id:
        return False
    # API v1 says checked/is_deleted; is_completed is the older name for checked.
    if task.get("checked") or task.get("is_completed") or task.get("is_deleted"):
        return True
    return due_value(task) != event.due


# ---------------------------------------------------------------------------
# Acting on the calendar
# ---------------------------------------------------------------------------


@dataclass
class Cleanup:
    deleted: int = 0
    # Our events still on the calendar afterwards.
    kept: list[MarkedEvent] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def list_marked(calendar: Calendar, private_prop: str, now: datetime, tz: tzinfo) -> list[MarkedEvent]:
    """Our events from the last CLEANUP_DAYS through today. The marker is checked
    on every event returned, whatever the calendar was asked to filter on."""
    today = now.astimezone(tz).date()
    start = datetime.combine(today - timedelta(days=CLEANUP_DAYS), time.min, tz)
    end = datetime.combine(today + timedelta(days=1), time.min, tz)
    events = (marked_event(raw, tz) for raw in calendar.list(private_prop, start, end))
    return [e for e in events if e is not None]


def clean_up(calendar: Calendar, get_task: Callable[[str], dict], now: datetime, tz: tzinfo) -> Cleanup:
    """Delete our events that are over or whose task is done, deleted or re-dated.

    Raises RuntimeError if the calendar can't be listed. A failed delete or task
    lookup keeps that event and is reported in `errors`.
    """
    result = Cleanup()
    lookup = _TaskLookup(get_task, result.errors)
    stale = []
    for event in list_marked(calendar, MARKER_FILTER, now, tz):
        task = None if event.end <= now else lookup(event.task_id)
        (stale if is_stale(event, task, now) else result.kept).append(event)
    _delete_all(calendar, stale, result)
    return result


def remove_task_events(calendar: Calendar, task_id: str, now: datetime, tz: tzinfo) -> Cleanup:
    """Delete the events of a task that was just completed."""
    events = list_marked(calendar, f"{TASK_KEY}={task_id}", now, tz)
    result = Cleanup()
    _delete_all(calendar, [e for e in events if e.task_id == task_id], result)
    return result


def _delete_all(calendar: Calendar, events: list[MarkedEvent], result: Cleanup) -> None:
    for n, event in enumerate(events):
        try:
            calendar.delete(event.id)
        except RuntimeError as exc:
            result.errors.append(f"couldn't delete a calendar event: {exc}")
            result.kept.append(event)
            if _calendar_is_down(exc):
                result.kept += events[n + 1:]
                return
        else:
            result.deleted += 1


class _TaskLookup:
    """Fetches tasks for cleanup: a failure is recorded and gives None, and once
    Todoist can't be reached the rest aren't tried, so an outage costs one timeout."""

    def __init__(self, get_task: Callable[[str], dict], errors: list[str]):
        self._get_task, self._errors, self._offline = get_task, errors, False

    def __call__(self, task_id: str) -> dict | None:
        if self._offline:
            return None
        try:
            return self._get_task(task_id)
        except TodoistAPIError as exc:
            self._offline = isinstance(exc, TodoistNetworkError)
            # A 404 would repeat until the event ends, and there's nothing to do about it.
            if exc.status != 404:
                self._errors.append(f"couldn't check a scheduled task: {exc}")
            return None


def create_events(
    calendar: Calendar, placements: list[Placement], today: date, describe: Callable[[str], str]
) -> tuple[list[str | None], list[Unplaced], list[str]]:
    """Write the placements: (ids of the events created, tasks that failed, errors).
    Stops at a failure the next event would hit too."""
    created: list[str | None] = []
    failed: list[Unplaced] = []
    errors: list[str] = []
    down = False
    for p in placements:
        if not down:
            try:
                props = event_props(p.task_id, today, p.due)
                created.append(calendar.create(p.title, p.start, p.end, describe(p.task_id), props))
                continue
            except RuntimeError as exc:
                errors.append(f"couldn't create a calendar event: {exc}")
                down = _calendar_is_down(exc)
        failed.append(Unplaced(p.task_id, p.title, "the calendar event couldn't be created"))
    return created, failed, errors


def _calendar_is_down(exc: RuntimeError) -> bool:
    """A recognized gog failure (auth, network, quota, gog missing) isn't about one event."""
    return tracker.gog_error_kind(str(exc)) is not None
