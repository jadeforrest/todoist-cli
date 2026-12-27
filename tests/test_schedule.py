"""Tests for schedule.py: placing today's tasks on the calendar and deciding what to delete."""

import dataclasses
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from hypothesis import given, settings, strategies as st

from todoist_cli import planner, schedule, todone_core
from todoist_cli.client import TodoistAPIError, TodoistNetworkError
from todoist_cli.schedule import MarkedEvent, Placement, Unplaced

TZ = ZoneInfo("America/Los_Angeles")
MONDAY = date(2026, 11, 16)
SATURDAY = date(2026, 11, 21)
UTC = timezone.utc


def at(hour, minute=0, day=MONDAY, second=0):
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=TZ)


def config(**changes):
    """The real defaults: 9:00-17:00, Monday to Friday only."""
    return dataclasses.replace(planner.load_config("/nonexistent/plan.toml"), timezone=TZ, **changes)


def task(task_id, due="2026-11-16", content=None, priority=1, key="date", **extra):
    return {"id": task_id, "content": content or f"{task_id} 1h", "priority": priority,
            "due": {key: due, "date": due[:10] if key == "datetime" else due}, **extra}


def plan(tasks, busy=(), existing=(), now=at(8), **changes):
    cfg = config(**changes)
    items = planner.build_items(tasks, None, now.astimezone(TZ).date(), cfg)
    return schedule.plan_today(items, {t["id"]: t for t in tasks}, list(busy), list(existing), cfg, now)


def times(placed):
    return {p.task_id: (p.start, p.end) for p in placed}


def marked(event_id="e1", task_id="t1", start=at(9), end=at(10), day="2026-11-16", due="2026-11-16"):
    return MarkedEvent(event_id, task_id, day, due, start, end)


def raw_event(event_id="e1", task_id="t1", start=at(9), end=at(10), day=MONDAY, due="2026-11-16", **extra):
    return {"id": event_id, "summary": "x", "status": "confirmed",
            "start": {"dateTime": start.isoformat()}, "end": {"dateTime": end.isoformat()},
            "extendedProperties": {"private": schedule.event_props(task_id, day, due)}, **extra}


# ---------------------------------------------------------------------------
# Due dates and times
# ---------------------------------------------------------------------------


class TestDue:
    @pytest.mark.parametrize("key", ["date", "datetime"])
    @pytest.mark.parametrize("value, expected", [
        ("2026-11-16T15:00:00", at(15)),  # floating: wall-clock time here
        ("2026-11-16T23:00:00Z", at(15)),
        ("2026-11-16T23:00:00.000000Z", at(15)),
        ("2026-11-16T18:00:00-05:00", at(15)),
    ])
    def test_time_is_read_from_either_field(self, key, value, expected):
        due = schedule.due_time(task("a", value, key=key), TZ)
        assert due == expected and due.utcoffset() == expected.utcoffset()

    @pytest.mark.parametrize("due", [None, {}, {"date": "2026-11-16"}, {"date": "2026-11-16", "datetime": None}])
    def test_no_time_of_day(self, due):
        assert schedule.due_time({"id": "a", "due": due}, TZ) is None

    def test_value_keeps_the_time_so_a_changed_time_is_a_change(self):
        assert schedule.due_value(task("a", "2026-11-16T15:00:00")) == "2026-11-16T15:00:00"
        assert schedule.due_value(task("a", "2026-11-16T15:00:00", key="datetime")) == "2026-11-16T15:00:00"
        assert schedule.due_value({"id": "a", "due": None}) == ""


# ---------------------------------------------------------------------------
# Reading events back
# ---------------------------------------------------------------------------


class TestMarkedEvent:
    def test_reads_what_we_write(self):
        assert schedule.marked_event(raw_event(), TZ) == marked()

    def test_props_are_the_marker_task_day_and_due(self):
        assert schedule.event_props("t1", MONDAY, "2026-11-13") == {
            "todone_schedule": "1", "todone_task_id": "t1", "todone_date": "2026-11-16", "todone_due": "2026-11-13",
        }
        assert schedule.MARKER_FILTER == "todone_schedule=1"

    @pytest.mark.parametrize("extra", [
        {"extendedProperties": None},
        {"extendedProperties": {}},
        {"extendedProperties": {"private": {}}},
        {"extendedProperties": {"private": {"todone_task_id": "t1", "todone_date": "2026-11-16", "todone_due": "x"}}},
        {"extendedProperties": {"private": {**schedule.event_props("t1", MONDAY, "x"), "todone_schedule": "0"}}},
        {"extendedProperties": {"shared": schedule.event_props("t1", MONDAY, "x")}},
        {"extendedProperties": {"private": {"todone_schedule": "1"}}},
        {"extendedProperties": {"private": schedule.event_props("", MONDAY, "x")}},
        {"extendedProperties": {"private": schedule.event_props("t1", MONDAY, "")}},
        {"id": None},
        {"status": "cancelled"},
        {"recurrence": ["RRULE:FREQ=DAILY"]},
        {"recurringEventId": "series"},
        {"start": None},
        {"end": {}},
        {"end": {"dateTime": "soon"}},
    ])
    def test_anything_not_certainly_ours_is_left_alone(self, extra):
        assert schedule.marked_event({**raw_event(), **extra}, TZ) is None

    def test_an_event_without_extended_properties(self):
        raw = raw_event()
        del raw["extendedProperties"]
        assert schedule.marked_event(raw, TZ) is None

    def test_made_all_day_runs_to_midnight_here(self):
        raw = {**raw_event(), "start": {"date": "2026-11-16"}, "end": {"date": "2026-11-17"}}
        event = schedule.marked_event(raw, TZ)
        assert (event.start, event.end) == (at(0), at(0, day=date(2026, 11, 17)))


# ---------------------------------------------------------------------------
# Placing
# ---------------------------------------------------------------------------


class TestTodaysItems:
    def test_is_todones_today_view(self):
        cfg = config()
        tasks = [task("over", "2026-11-13"), task("today"), task("later", "2026-11-17"),
                 {"id": "deadline", "content": "x", "deadline": {"date": "2026-11-16"}}]
        items = planner.build_items(tasks, None, MONDAY, cfg)
        view = todone_core.place_items(items, {i.id: i.due_date for i in items}, MONDAY,
                                       planner.plan_buckets(MONDAY, cfg))
        chosen = [i.id for i in schedule.todays_items(items, MONDAY)]
        assert chosen == ["over", "today"] == view["overdue"] + view["today"]


class TestTimedTasks:
    @pytest.mark.parametrize("key", ["date", "datetime"])
    @pytest.mark.parametrize("value", ["2026-11-16T15:00:00", "2026-11-16T23:00:00Z"])
    def test_uses_its_set_time_even_when_busy(self, key, value):
        placed, unplaced = plan([task("a", value, key=key)], busy=[(at(9), at(17))])
        assert placed == [Placement("a", "a 1h", value, at(15), at(16))] and unplaced == []

    def test_outside_working_hours_is_fine(self):
        assert times(plan([task("a", "2026-11-16T20:00:00")])[0]) == {"a": (at(20), at(21))}

    def test_skipped_once_its_end_has_passed(self):
        tasks = [task("a", "2026-11-16T10:00:00")]
        assert times(plan(tasks, now=at(10, 59))[0]) == {"a": (at(10), at(11))}  # under way
        placed, unplaced = plan(tasks, now=at(11))
        assert placed == [] and unplaced == [Unplaced("a", "a 1h", "its time has passed")]

    def test_overdue_timed_task_gets_a_free_block_today(self):
        assert times(plan([task("a", "2026-11-13T15:00:00")])[0]) == {"a": (at(9), at(10))}

    def test_utc_time_that_is_yesterday_here_counts_as_overdue(self):
        # 03:00Z on the 16th is 19:00 on the 15th in Los Angeles.
        assert times(plan([task("a", "2026-11-16T03:00:00Z")])[0]) == {"a": (at(9), at(10))}

    def test_time_that_is_tomorrow_here_is_not_scheduled_today(self):
        tokyo = ZoneInfo("Asia/Tokyo")
        now = datetime(2026, 11, 16, 9, tzinfo=tokyo)
        cfg = dataclasses.replace(config(), timezone=tokyo)
        t = task("a", "2026-11-16T22:00:00Z")  # 07:00 on the 17th in Tokyo
        items = planner.build_items([t], None, MONDAY, cfg)
        assert schedule.plan_today(items, {"a": t}, [], [], cfg, now) == (
            [], [Unplaced("a", "a 1h", "it's due after today")])

    def test_length_survives_a_clock_change(self):
        # Clocks go back at 02:00 on 2026-11-01.
        day = date(2026, 11, 1)
        placed, _ = plan([task("a", "2026-11-01T00:30:00", content="a 2h")], now=at(0, day=day))
        start, end = times(placed)["a"]
        assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(hours=2)
        assert (end.hour, end.minute) == (1, 30)


class TestUntimedTasks:
    def test_priority_order_then_longest_overdue_then_title(self):
        tasks = [
            task("p4", priority=1), task("p1", priority=4), task("p2b", priority=3, content="b 1h"),
            task("p2a", priority=3, content="A 1h"), task("p2old", "2026-11-10", priority=3, content="z 1h"),
        ]
        placed, unplaced = plan(tasks)
        assert [(p.task_id, p.start.hour) for p in placed] == [
            ("p1", 9), ("p2old", 10), ("p2a", 11), ("p2b", 12), ("p4", 13)]
        assert unplaced == []

    def test_goes_around_busy_time_in_one_block(self):
        # The 30 minutes before the meeting are too short, so the whole hour waits.
        placed, _ = plan([task("a")], busy=[(at(9, 30), at(11)), (at(10), at(12))])
        assert times(placed) == {"a": (at(12), at(13))}

    def test_a_gap_exactly_long_enough_is_used(self):
        assert times(plan([task("a")], busy=[(at(10), at(17))])[0]) == {"a": (at(9), at(10))}
        assert times(plan([task("a")], busy=[(at(9), at(16))])[0]) == {"a": (at(16), at(17))}

    def test_a_small_task_can_use_a_gap_a_bigger_one_could_not(self):
        placed, unplaced = plan([task("big", priority=4, content="big 2h"), task("small", content="small 30m")],
                                busy=[(at(9, 30), at(17))])
        assert times(placed) == {"small": (at(9), at(9, 30))}
        assert unplaced == [Unplaced("big", "big 2h", "no free 2h block left today")]

    def test_avoids_a_timed_task_placed_in_the_same_run(self):
        placed, _ = plan([task("a", priority=4), task("b", "2026-11-16T09:00:00")])
        assert times(placed) == {"b": (at(9), at(10)), "a": (at(10), at(11))}

    def test_starts_at_the_next_whole_minute(self):
        assert times(plan([task("a")], now=at(11, 7))[0])["a"][0] == at(11, 7)
        assert times(plan([task("a")], now=at(11, 7, second=1))[0])["a"][0] == at(11, 8)

    def test_after_hours(self):
        for now in (at(17), at(18)):
            assert plan([task("a")], now=now) == ([], [Unplaced("a", "a 1h", "today's working hours are over")])

    def test_parent_whose_subtasks_carry_the_work_is_skipped(self):
        child = {"id": "kid", "content": "kid", "parent_id": "a", "project_id": "p"}
        assert plan([task("a", content="a"), child]) == ([], [])

    def test_default_size(self):
        assert times(plan([task("a", content="no size")])[0]) == {"a": (at(9), at(9, 30))}

    def test_stores_the_due_date_the_task_had(self):
        assert [p.due for p in plan([task("a", "2026-11-13")])[0]] == ["2026-11-13"]


class TestDaysWithoutHours:
    @pytest.mark.parametrize("now, changes", [
        (at(8, day=SATURDAY), {}),
        (at(8, day=SATURDAY), {"working_hours": {i: (time(9), time(17)) for i in range(7)}}),
        (at(8, day=SATURDAY), {"working_hours": {}}),
        (at(8, day=MONDAY), {"days_off": {MONDAY}}),
        (at(8, day=MONDAY), {"working_hours": {}}),
    ])
    def test_places_timed_tasks_and_reports_the_rest(self, now, changes):
        day = now.date().isoformat()
        placed, unplaced = plan([task("timed", f"{day}T10:00:00"), task("untimed", day)], now=now, **changes)
        assert times(placed) == {"timed": (now.replace(hour=10), now.replace(hour=11))}
        assert unplaced == [Unplaced("untimed", "untimed 1h", "today has no working hours")]


class TestExistingEvents:
    def test_scheduled_task_is_not_placed_again_and_its_time_is_busy(self):
        placed, unplaced = plan([task("a", priority=4), task("new")], existing=[marked(task_id="a")])
        assert times(placed) == {"new": (at(10), at(11))} and unplaced == []

    def test_expired_event_frees_its_task_for_a_new_slot(self):
        old = marked(task_id="a", start=at(9), end=at(10))
        assert times(plan([task("a")], existing=[old], now=at(10))[0]) == {"a": (at(10), at(11))}
        assert plan([task("a")], existing=[old], now=at(9, 59)) == ([], [])

    def test_an_event_made_on_another_day_does_not_count_as_scheduled(self):
        old = marked(task_id="a", day="2026-11-15", start=at(9), end=at(10))
        assert times(plan([task("a")], existing=[old])[0]) == {"a": (at(10), at(11))}


quarter_hours = st.integers(0, 95)


@st.composite
def days(draw):
    busy = []
    for _ in range(draw(st.integers(0, 6))):
        start = draw(quarter_hours)
        busy.append((at(0) + timedelta(minutes=15 * start),
                     at(0) + timedelta(minutes=15 * (start + draw(st.integers(1, 12))))))
    tasks = [
        task(f"t{n}", draw(st.sampled_from(["2026-11-16", "2026-11-12", "2026-11-16T13:00:00", "2026-11-17"])),
             content=f"t{n} {draw(st.integers(0, 200))}m", priority=draw(st.integers(1, 4)))
        for n in range(draw(st.integers(0, 8)))
    ]
    return tasks, busy, at(0) + timedelta(minutes=draw(st.integers(0, 1439)))


class TestPlanProperties:
    @given(days())
    @settings(max_examples=300)
    def test_every_task_is_accounted_for_and_blocks_never_overlap(self, day):
        tasks, busy, now = day
        placed, unplaced = plan(tasks, busy, now=now)
        sizes = {t["id"]: planner.parse_size(t, 30) for t in tasks}
        wanted = {t["id"] for t in tasks if t["due"]["date"] != "2026-11-17" and sizes[t["id"]] > 0}
        assert sorted([p.task_id for p in placed] + [u.task_id for u in unplaced]) == sorted(wanted)
        timed = {t["id"] for t in tasks if "T" in t["due"]["date"]}
        taken = busy + [(p.start, p.end) for p in placed if p.task_id in timed]
        for p in placed:
            assert p.end - p.start == timedelta(minutes=sizes[p.task_id]) and p.end > now
            if p.task_id in timed:
                assert p.start == at(13)
                continue
            assert max(now, at(9)) <= p.start and p.end <= at(17)
            assert all(p.end <= s or p.start >= e for s, e in taken)
            taken.append((p.start, p.end))

    @given(days())
    @settings(max_examples=150)
    def test_scheduling_again_places_nothing_twice(self, day):
        tasks, busy, now = day
        placed, unplaced = plan(tasks, busy, now=now)
        existing = [marked(p.task_id, p.task_id, p.start, p.end) for p in placed]
        assert plan(tasks, busy, existing, now) == ([], unplaced)

    @given(days(), st.integers(1, 240))
    @settings(max_examples=150)
    def test_first_gap_agrees_with_trying_every_minute(self, day, minutes):
        _, busy, now = day
        window = (max(now, at(9)), at(17))
        length = timedelta(minutes=minutes)
        tries = (window[0] + timedelta(minutes=n) for n in range(480))
        expected = next((t for t in tries if t + length <= window[1]
                         and all(t + length <= s or t >= e for s, e in busy)), None)
        assert schedule.first_gap(window, busy, length) == expected


# ---------------------------------------------------------------------------
# Deciding what to delete
# ---------------------------------------------------------------------------


class TestIsStale:
    NOW = at(9, 30)

    def test_kept_while_the_task_is_unchanged(self):
        assert not schedule.is_stale(marked(), task("t1"), self.NOW)

    def test_ends_at_its_end_time(self):
        assert schedule.is_stale(marked(), task("t1"), at(10))
        assert schedule.is_stale(marked(), None, at(10))
        assert not schedule.is_stale(marked(), task("t1"), at(9, 59))

    @pytest.mark.parametrize("field", ["checked", "is_completed", "is_deleted"])
    def test_completed_or_deleted(self, field):
        assert schedule.is_stale(marked(), task("t1", **{field: True}), self.NOW)
        assert not schedule.is_stale(marked(), task("t1", **{field: False}), self.NOW)

    def test_failed_lookup_confirms_nothing(self):
        assert not schedule.is_stale(marked(), None, self.NOW)

    def test_answer_about_another_task_confirms_nothing(self):
        assert not schedule.is_stale(marked(), {}, self.NOW)
        assert not schedule.is_stale(marked(), task("other", checked=True), self.NOW)

    @pytest.mark.parametrize("due", [{"date": "2026-11-23"}, {"date": "2026-11-16T15:00:00"}, None])
    def test_due_date_changed(self, due):
        assert schedule.is_stale(marked(), {**task("t1"), "due": due}, self.NOW)

    def test_unchanged_overdue_task_is_kept(self):
        assert not schedule.is_stale(marked(due="2026-11-10"), task("t1", "2026-11-10"), self.NOW)


# ---------------------------------------------------------------------------
# Acting on the calendar
# ---------------------------------------------------------------------------


class StubCalendar:
    """Returns the same raw events whatever filter it's given, like a server that ignores it."""

    def __init__(self, events=(), fail=None):
        self.events, self.fail = list(events), fail or {}
        self.listed, self.deleted, self.created = [], [], []

    def list(self, private_prop, start, end):
        self.listed.append((private_prop, start, end))
        return self.events

    def delete(self, event_id):
        if event_id in self.fail:
            raise RuntimeError(self.fail[event_id])
        self.deleted.append(event_id)

    def create(self, summary, start, end, description, private_props):
        if summary in self.fail:
            raise RuntimeError(self.fail[summary])
        self.created.append((summary, start, end, description, private_props))
        return f"id-{summary}"


UNMARKED = {"id": "dentist", "summary": "t1 1h", "start": {"dateTime": at(9).isoformat()},
            "end": {"dateTime": at(10).isoformat()}}


class TestCleanUp:
    def run(self, calendar, tasks=(), now=at(9, 30)):
        found = {t["id"]: t for t in tasks}

        def get_task(task_id):
            self.lookups.append(task_id)
            if isinstance(found.get(task_id), dict):
                return found[task_id]
            raise TodoistAPIError("404 not found", status=404)

        self.lookups = []
        return schedule.clean_up(calendar, get_task, now, TZ)

    def test_lists_ours_from_thirty_days_ago_through_today(self):
        calendar = StubCalendar()
        assert self.run(calendar) == schedule.Cleanup()
        assert calendar.listed == [
            ("todone_schedule=1", at(0, day=date(2026, 10, 17)), at(0, day=date(2026, 11, 17)))]

    def test_deletes_ended_done_and_moved_events_and_keeps_the_rest(self):
        week_ago = date(2026, 11, 9)
        calendar = StubCalendar([
            raw_event("ended", "x", at(8), at(9)),
            raw_event("lastweek", "x", at(9, day=week_ago), at(10, day=week_ago), day=week_ago),
            raw_event("done", "done"), raw_event("moved", "moved"), raw_event("open", "open"),
            raw_event("overdue", "overdue", due="2026-11-10"), raw_event("unknown", "unknown"),
        ])
        result = self.run(calendar, [
            task("done", checked=True), task("moved", "2026-11-23"), task("open"), task("overdue", "2026-11-10"),
        ])
        assert calendar.deleted == ["ended", "lastweek", "done", "moved"]
        assert result.deleted == 4 and result.errors == []
        assert [e.id for e in result.kept] == ["open", "overdue", "unknown"]
        assert self.lookups == ["done", "moved", "open", "overdue", "unknown"]  # ended ones need none

    def test_unmarked_events_survive(self):
        # Same time and title as a scheduled task, already over, and returned by the filter.
        calendar = StubCalendar([UNMARKED, raw_event("ours")])
        assert self.run(calendar, now=at(23)).deleted == 1
        assert schedule.remove_task_events(calendar, "t1", at(9), TZ).deleted == 1
        assert calendar.deleted == ["ours", "ours"]

    def test_lookup_error_is_reported_and_keeps_the_event(self):
        calendar = StubCalendar([raw_event("a", "a"), raw_event("b", "b")])

        def get_task(task_id):
            if task_id == "a":
                raise TodoistAPIError("500 oops", status=500)
            return task("b", checked=True)

        result = schedule.clean_up(calendar, get_task, at(9, 30), TZ)
        assert calendar.deleted == ["b"] and [e.id for e in result.kept] == ["a"]
        assert result.errors == ["couldn't check a scheduled task: 500 oops"]

    def test_unreachable_todoist_is_asked_once(self):
        calls = []

        def get_task(task_id):
            calls.append(task_id)
            raise TodoistNetworkError("no route")

        calendar = StubCalendar([raw_event("a", "a"), raw_event("b", "b"), raw_event("old", "c", at(7), at(8))])
        result = schedule.clean_up(calendar, get_task, at(9, 30), TZ)
        assert calls == ["a"] and calendar.deleted == ["old"] and len(result.errors) == 1

    def test_one_failed_delete_does_not_stop_the_others(self):
        calendar = StubCalendar([raw_event("a", "a"), raw_event("b", "b")], fail={"a": "calendar is read-only"})
        result = self.run(calendar, now=at(23))
        assert calendar.deleted == ["b"] and result.deleted == 1 and [e.id for e in result.kept] == ["a"]
        assert result.errors == ["couldn't delete a calendar event: calendar is read-only"]

    def test_stops_deleting_when_the_calendar_is_down(self):
        calendar = StubCalendar([raw_event(i, i) for i in "abc"], fail={"b": "gog timed out deleting an event"})
        result = self.run(calendar, now=at(23))
        assert calendar.deleted == ["a"] and [e.id for e in result.kept] == ["b", "c"] and len(result.errors) == 1

    @given(st.lists(st.tuples(st.sampled_from(["marked", "none", "wrong", "shared"]), st.integers(0, 23))))
    def test_only_marked_events_are_ever_deleted(self, kinds):
        events = []
        for n, (kind, hour) in enumerate(kinds):
            raw = raw_event(f"{kind}{n}", "t1", at(hour), at(hour) + timedelta(minutes=30))
            private = raw["extendedProperties"]["private"]
            if kind == "none":
                del raw["extendedProperties"]
            elif kind == "wrong":
                private[schedule.MARKER_KEY] = "true"
            elif kind == "shared":
                raw["extendedProperties"] = {"shared": private}
            events.append(raw)
        calendar = StubCalendar(events)
        self.run(calendar, [task("t1", checked=True)], now=at(12))
        schedule.remove_task_events(calendar, "t1", at(12), TZ)
        ours = [e["id"] for e in events if e["id"].startswith("marked")]
        assert calendar.deleted == ours * 2


class TestRemoveTaskEvents:
    def test_asks_for_and_deletes_only_that_task(self):
        calendar = StubCalendar([raw_event("a", "a"), raw_event("b", "b"), UNMARKED])
        assert schedule.remove_task_events(calendar, "a", at(8), TZ).deleted == 1
        assert calendar.deleted == ["a"] and calendar.listed[0][0] == "todone_task_id=a"


class TestCreateEvents:
    PLACEMENTS = [Placement(i, i.upper(), "2026-11-13", at(9), at(10)) for i in "abc"]

    def create(self, calendar):
        return schedule.create_events(calendar, self.PLACEMENTS, MONDAY, lambda task_id: f"url/{task_id}")

    def test_writes_each_with_its_properties(self):
        calendar = StubCalendar()
        assert self.create(calendar) == (["id-A", "id-B", "id-C"], [], [])
        assert calendar.created[0] == (
            "A", at(9), at(10), "url/a",
            {"todone_schedule": "1", "todone_task_id": "a", "todone_date": "2026-11-16", "todone_due": "2026-11-13"},
        )

    def test_one_failure_is_reported_and_the_rest_written(self):
        ids, failed, errors = self.create(StubCalendar(fail={"B": "bad title"}))
        assert ids == ["id-A", "id-C"]
        assert failed == [Unplaced("b", "B", "the calendar event couldn't be created")]
        assert errors == ["couldn't create a calendar event: bad title"]

    def test_stops_when_the_calendar_is_down(self):
        calendar = StubCalendar(fail={"B": "oauth2: invalid_grant"})
        ids, failed, errors = self.create(calendar)
        assert ids == ["id-A"] and [f.task_id for f in failed] == ["b", "c"] and len(errors) == 1
        assert len(calendar.created) == 1
