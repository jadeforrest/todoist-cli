"""The Schedule button and its cleanup, end to end over the in-memory Todoist and calendar."""

import json
from datetime import date, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest

from todoist_cli import planner, schedule, todone_fake, todone_server, tracker
from todoist_cli.client import TodoistAPIError

from tests.conftest import TEST_ACCOUNT
from tests.test_cli import _run_cli
from tests.test_todone_core import MONDAY, TZ, make_app

SATURDAY = date(2026, 11, 21)


def task(task_id, due="2026-11-16", priority=1, minutes=60, **extra):
    return {"id": task_id, "content": f"{task_id} {minutes}m", "priority": priority, "project_id": "work",
            "labels": [], "due": {"date": due, "string": due, "is_recurring": False}, **extra}


def app_with(*tasks, today=MONDAY, hour=8, **kwargs):
    """Hours 9-14 with the fake's meetings at 10-11 and 12:30-13; background work runs at once."""
    sample = todone_fake.sample_data(today)
    client = todone_fake.FakeClient(list(tasks), sample.projects, sample.sections, [])
    app = make_app(today=today, hour=hour, client=client, **kwargs)
    app.services.run_in_background = lambda fn: fn()
    app.client, app.calendar = client, app.services.events
    return app


def spans(app):
    """{task id: "HH:MM-HH:MM"} of the marked events on the calendar."""
    out = {}
    for e in app.calendar.events.values():
        start, end = (datetime.fromisoformat(e[k]["dateTime"]).astimezone(TZ) for k in ("start", "end"))
        out[e["extendedProperties"]["private"][schedule.TASK_KEY]] = f"{start:%H:%M}-{end:%H:%M}"
    return out


def add_unmarked(app, event_id="dentist"):
    """A real appointment that looks just like a scheduled task, and that every list call returns."""
    raw = {"id": event_id, "status": "confirmed", "summary": "a 60m",
           "start": {"dateTime": datetime(2026, 11, 16, 9, tzinfo=TZ).isoformat()},
           "end": {"dateTime": datetime(2026, 11, 16, 10, tzinfo=TZ).isoformat()},
           "extendedProperties": {"private": {}}}
    app.calendar.events[event_id] = raw
    listed = app.calendar.list
    app.calendar.list = lambda *a: [json.loads(json.dumps(raw))] + listed(*a)


class TestScheduleToday:
    def test_creates_events_for_the_today_view_and_reports_the_rest(self):
        app = app_with(
            task("late", "2026-11-13", priority=2), task("urgent", priority=4),
            task("call", "2026-11-16T12:00:00", minutes=30), task("huge", minutes=300),
            task("tomorrow", "2026-11-17"),
        )
        before = json.dumps(app.client.tasks)
        snap = app.schedule_today()
        assert snap["schedule"] == {
            "created": 3,
            "unplaced": [{"id": "huge", "title": "huge 300m", "reason": "no free 5h block left today"}],
            "error": None,
        }
        assert spans(app) == {"call": "12:00-12:30", "urgent": "09:00-10:00", "late": "11:00-12:00"}
        assert snap["today"] == "2026-11-16" and len(snap["overdue"]) == 1
        assert json.dumps(app.client.tasks) == before  # nothing in Todoist changes

    def test_events_are_free_marked_and_link_to_the_task(self):
        app = app_with(task("late", "2026-11-13"))
        app.schedule_today()
        (event,) = app.calendar.events.values()
        assert event["summary"] == "late 60m" and event["transparency"] == "transparent"
        assert event["description"] == "https://app.todoist.com/app/task/late"
        assert event["extendedProperties"]["private"] == {
            "todone_schedule": "1", "todone_task_id": "late", "todone_date": "2026-11-16", "todone_due": "2026-11-13"}

    def test_twice_creates_no_duplicates_and_a_new_task_avoids_the_first_run(self):
        app = app_with(task("a"))
        app.schedule_today()
        assert app.schedule_today()["schedule"] == {"created": 0, "unplaced": [], "error": None}
        app.client.tasks["b"] = task("b", priority=4)
        assert app.schedule_today()["schedule"]["created"] == 1
        assert spans(app) == {"a": "09:00-10:00", "b": "11:00-12:00"}

    def test_an_expired_event_is_replaced_by_a_new_slot(self):
        app = app_with(task("a"))
        app.schedule_today()
        app.clock.when += timedelta(hours=3)
        assert app.schedule_today()["schedule"]["created"] == 1
        assert spans(app) == {"a": "11:00-12:00"}

    def test_a_rescheduled_task_moves_to_its_new_time(self):
        app = app_with(task("a"))
        app.schedule_today()
        app.client.tasks["a"]["due"]["date"] = "2026-11-16T13:00:00"
        app.schedule_today()
        assert spans(app) == {"a": "13:00-14:00"}

    def test_reads_busy_times_afresh(self):
        app = app_with(task("a"))
        app.refresh()
        app.schedule_today()
        assert len(app.busy_calls) == 2

    def test_weekend_places_timed_tasks_and_reports_the_others(self):
        app = app_with(task("timed", "2026-11-21T10:00:00"), task("untimed", "2026-11-21"), today=SATURDAY)
        app.services.config.working_hours = planner.load_config("/nonexistent/plan.toml").working_hours
        assert app.schedule_today()["schedule"] == {
            "created": 1, "error": None,
            "unplaced": [{"id": "untimed", "title": "untimed 60m", "reason": "today has no working hours"}],
        }
        assert spans(app) == {"timed": "10:00-11:00"}

    def test_unreadable_busy_times_create_nothing(self):
        app = app_with(task("a"), busy_error="boom")
        app.services.calendar_help = lambda message: f"fix {message}"
        result = app.schedule_today()["schedule"]
        assert result == {"created": 0, "unplaced": [], "error": "couldn't read the calendar: boom\nfix boom"}
        assert app.calendar.events == {}

    def test_unlistable_events_create_nothing(self):
        app = app_with(task("a"))
        app.calendar.list = MagicMock(side_effect=RuntimeError("boom"))
        result = app.schedule_today()["schedule"]
        assert result == {"created": 0, "unplaced": [], "error": "couldn't list scheduled events: boom"}
        assert app.calendar.events == {}

    def test_failed_creates_and_deletes_are_shown(self):
        app = app_with(task("a"), task("b"))
        app.schedule_today()
        app.clock.when += timedelta(hours=2, minutes=30)  # a's event is over, b's isn't
        app.calendar.delete = MagicMock(side_effect=RuntimeError("read-only"))
        app.calendar.create = MagicMock(side_effect=RuntimeError("bad title"))
        result = app.schedule_today()["schedule"]
        assert result == {
            "created": 0,
            "unplaced": [{"id": "a", "title": "a 60m", "reason": "the calendar event couldn't be created"}],
            "error": "couldn't delete a calendar event: read-only\ncouldn't create a calendar event: bad title",
        }

    def test_unmarked_events_survive_and_ordinary_snapshots_have_no_schedule(self):
        app = app_with(task("a"))
        add_unmarked(app)
        app.schedule_today()
        app.clock.when += timedelta(hours=12)
        app.schedule_today()
        assert list(app.calendar.events) == ["dentist"]
        assert "schedule" not in app.refresh()


class TestCleanupSchedule:
    def test_keeps_open_tasks_and_removes_done_moved_and_past(self):
        app = app_with(task("open", priority=4), task("done", priority=3), task("moved", priority=2),
                       task("overdue", "2026-11-10", minutes=30))
        app.schedule_today()
        assert len(app.calendar.events) == 4
        assert app.cleanup_schedule() == {"deleted": 0, "error": None}
        app.client.close_task("done")  # completed elsewhere, so only cleanup can notice
        app.client.tasks["moved"]["due"]["date"] = "2026-11-18"
        assert app.cleanup_schedule() == {"deleted": 2, "error": None}
        assert set(spans(app)) == {"open", "overdue"}
        app.clock.when += timedelta(days=1)
        assert app.cleanup_schedule() == {"deleted": 2, "error": None}
        assert app.calendar.events == {}

    def test_completed_recurring_task_is_removed(self):
        rule = {"date": "2026-11-16", "string": "every 3 days", "is_recurring": True}
        app = app_with(task("water", due="2026-11-16") | {"due": rule})
        app.schedule_today()
        app.client.close_task("water")
        assert app.client.tasks["water"]["due"]["date"] == "2026-11-19"
        assert app.cleanup_schedule()["deleted"] == 1

    def test_failed_lookup_keeps_the_event_and_is_reported(self, capsys):
        app = app_with(task("a"))
        app.schedule_today()
        app.client.get_task = MagicMock(side_effect=TodoistAPIError("500", status=500))
        assert app.cleanup_schedule() == {"deleted": 0, "error": "couldn't check a scheduled task: 500"}
        assert set(spans(app)) == {"a"} and "500" in capsys.readouterr().err

    def test_a_task_todoist_no_longer_has_keeps_its_event(self):
        app = app_with(task("a"))
        app.schedule_today()
        del app.client.tasks["a"]
        assert app.cleanup_schedule() == {"deleted": 0, "error": None}
        assert set(spans(app)) == {"a"}

    def test_unmarked_events_survive(self):
        app = app_with(task("a"))
        app.schedule_today()
        add_unmarked(app)
        app.clock.when += timedelta(hours=12)
        assert app.cleanup_schedule()["deleted"] == 1
        assert list(app.calendar.events) == ["dentist"]


class TestComplete:
    def test_removes_that_tasks_event_only(self):
        app = app_with(task("a"), task("b"))
        app.schedule_today()
        add_unmarked(app)
        snap = app.complete("a")
        assert set(app.calendar.events) == {"dentist", "e2"} and [t["id"] for t in snap["today_tasks"]] == ["b"]

    def test_the_calendar_is_not_waited_for(self):
        app = app_with(task("a"))
        app.schedule_today()
        deferred = []
        app.services.run_in_background = deferred.append
        app.complete("a")
        assert len(app.calendar.events) == 1
        deferred[0]()
        assert app.calendar.events == {}

    def test_a_task_that_could_not_be_closed_keeps_its_event(self):
        app = app_with(task("a"))
        app.schedule_today()
        app.client.close_task = MagicMock(side_effect=TodoistAPIError("no"))
        with pytest.raises(TodoistAPIError):
            app.complete("a")
        assert len(app.calendar.events) == 1

    def test_a_failed_delete_is_logged(self, capsys):
        app = app_with(task("a"))
        app.schedule_today()
        app.calendar.delete = MagicMock(side_effect=RuntimeError("read-only"))
        app.complete("a")
        assert "read-only" in capsys.readouterr().err


class TestCalendarFailures:
    @pytest.mark.parametrize("error", [RuntimeError("boom"), ValueError("odd"), KeyError("id")])
    def test_never_break_complete_refresh_or_cleanup(self, error, capsys):
        app = app_with(task("a"), task("b"))
        app.schedule_today()
        app.services.events = MagicMock(**{f"{m}.side_effect": error for m in ("list", "create", "delete")})
        assert [t["id"] for t in app.complete("a")["today_tasks"]] == ["b"]
        assert app.cleanup_schedule() == {"deleted": 0, "error": str(error)}
        out = todone_server.handle(app, {"id": 1, "method": "cleanup_schedule"})
        assert out == {"id": 1, "result": {"deleted": 0, "error": str(error)}}
        assert app.refresh()["today_tasks"][0]["id"] == "b"

    def test_refresh_never_touches_scheduled_events(self):
        app = app_with(task("a"))
        app.services.events = MagicMock()
        app.refresh(force_calendar=True)
        assert app.services.events.mock_calls == []


class TestServer:
    def test_exposes_schedule_today(self):
        out = todone_server.handle(app_with(task("a")), {"id": 1, "method": "schedule_today"})
        assert out["result"]["schedule"]["created"] == 1

    def test_fake_mode_never_runs_a_command(self, tmp_path):
        with patch("subprocess.run", side_effect=AssertionError("ran a command")):
            app = todone_server.Todone(todone_server.fake_services(tmp_path / "none.toml"))
            assert app.schedule_today()["schedule"]["error"] is None
            assert app.cleanup_schedule()["error"] is None


class TestCleanupCommand:
    def run(self, *events, fail=None, get_task=None):
        """Run `todoist schedule-cleanup` against `events`; returns the deleted ids."""
        deleted = []

        def gog(cmd, **kwargs):
            if cmd[2] == "events":
                stdout = json.dumps({"events": list(events)})
                return MagicMock(returncode=1 if fail else 0, stdout=stdout, stderr=fail or "")
            deleted.append(cmd[4])
            return MagicMock(returncode=0, stdout="", stderr="")

        self.deleted = deleted
        with patch("subprocess.run", side_effect=gog) as self.gog:
            _run_cli(["schedule-cleanup"], lambda c: setattr(c.get_task, "side_effect", get_task))
        return deleted

    @staticmethod
    def event(event_id, hours):
        """An event of ours ending `hours` from now."""
        end = datetime.now(TZ) + timedelta(hours=hours)
        return {"id": event_id, "start": {"dateTime": (end - timedelta(hours=1)).isoformat()},
                "end": {"dateTime": end.isoformat()},
                "extendedProperties": {"private": schedule.event_props("t1", end.date(), "2026-11-16")}}

    def test_removes_what_is_over_and_says_so(self, capsys):
        unmarked = {**self.event("dentist", -5), "extendedProperties": {}}
        kept = task("t1")
        assert self.run(self.event("old", -5), unmarked, self.event("live", 5), get_task=lambda i: kept) == ["old"]
        assert capsys.readouterr() == ("Removed 1 scheduled event(s); 1 kept.\n", "")
        assert TEST_ACCOUNT in self.gog.call_args_list[0][0][0]

    def test_a_calendar_failure_exits_1_with_help(self, capsys):
        with pytest.raises(SystemExit) as exc:
            self.run(fail="oauth2: invalid_grant")
        err = capsys.readouterr().err
        assert exc.value.code == 1 and err.startswith("ERROR: oauth2: invalid_grant\n")
        assert tracker.REAUTH_COMMAND in err
        with pytest.raises(SystemExit):
            self.run(fail="odd")
        assert capsys.readouterr().err == "ERROR: odd\n"

    def test_an_unchecked_task_is_a_warning_and_exits_1(self, capsys):
        with pytest.raises(SystemExit) as exc:
            self.run(self.event("live", 5), get_task=TodoistAPIError("500", status=500))
        assert exc.value.code == 1 and self.deleted == []
        assert capsys.readouterr() == (
            "Removed 0 scheduled event(s); 1 kept.\n", "  WARNING: couldn't check a scheduled task: 500\n")
