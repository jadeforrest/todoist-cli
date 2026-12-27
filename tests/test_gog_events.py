"""The exact gog commands behind the Schedule button, and reading their output. gog never runs."""

import json
import subprocess
from datetime import date, datetime
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from todoist_cli import schedule, tracker

from tests.conftest import TEST_ACCOUNT as ACCOUNT

TZ = ZoneInfo("America/Los_Angeles")
START = datetime(2026, 11, 16, 9, tzinfo=TZ)
END = datetime(2026, 11, 16, 10, tzinfo=TZ)
EVENTS = tracker.GogEvents(ACCOUNT)


def gog(stdout="", stderr="", returncode=0):
    """Patch subprocess.run to answer as gog would."""
    return patch("subprocess.run", return_value=MagicMock(returncode=returncode, stdout=stdout, stderr=stderr))


def command(mock_run):
    mock_run.assert_called_once()
    assert mock_run.call_args.kwargs == {"capture_output": True, "text": True, "timeout": 30}
    return mock_run.call_args[0][0]


class TestCreate:
    PROPS = schedule.event_props("t1", date(2026, 11, 16), "2026-11-13")

    def create(self):
        return EVENTS.create("Write report", START, END, "https://example.com/t1", self.PROPS)

    def test_exact_command_free_no_guests_no_notifications_and_marked(self):
        with gog('{"id": "e1"}') as run:
            self.create()
        cmd = command(run)
        assert cmd == [
            "gog", "calendar", "create", "primary", "-a", ACCOUNT,
            "--summary", "Write report",
            "--from", "2026-11-16T09:00:00-08:00", "--to", "2026-11-16T10:00:00-08:00",
            "--transparency", "free", "--no-input",
            "--description", "https://example.com/t1",
            "--private-prop", "todone_schedule=1",
            "--private-prop", "todone_task_id=t1",
            "--private-prop", "todone_date=2026-11-16",
            "--private-prop", "todone_due=2026-11-13",
            "--send-updates", "none", "-j",
        ]
        assert not any("attendee" in arg or "guest" in arg for arg in cmd)

    @pytest.mark.parametrize("stdout, expected", [
        ('{"id": "e1"}', "e1"),
        ('{"event": {"id": "e2"}}', "e2"),
        ('{"event": {}}', None),
        ('{"event": "e3"}', None),
        ("{}", None),
        ('["e1"]', None),
        ("created", None),
        ("", None),
    ])
    def test_id_is_found_where_it_may_be_and_its_absence_is_not_a_failure(self, stdout, expected):
        with gog(stdout):
            assert self.create() == expected

    def test_failure_carries_gogs_message(self):
        with gog(stderr="calendar is read-only\n", returncode=1), pytest.raises(RuntimeError) as exc:
            self.create()
        assert str(exc.value) == "calendar is read-only"
        with gog(returncode=1), pytest.raises(RuntimeError, match="^gog calendar create failed$"):
            self.create()


class TestList:
    def list(self):
        return EVENTS.list("todone_schedule=1", START, END)

    def test_exact_command(self):
        with gog('{"events": []}') as run:
            assert self.list() == []
        assert command(run) == [
            "gog", "calendar", "events", "primary", "-a", ACCOUNT,
            "--from", "2026-11-16T09:00:00-08:00", "--to", "2026-11-16T10:00:00-08:00",
            "--private-prop-filter", "todone_schedule=1", "--all-pages", "-j", "--no-input",
        ]

    def test_several_events_are_read_and_only_marked_ones_recognized(self):
        def event(event_id, private):
            return {"id": event_id, "summary": "Write", "status": "confirmed",
                    "start": {"dateTime": "2026-11-16T09:00:00-08:00", "timeZone": "America/Los_Angeles"},
                    "end": {"dateTime": "2026-11-16T10:00:00-08:00"},
                    **({"extendedProperties": {"private": private}} if private else {})}

        payload = {"events": [
            event("e1", schedule.event_props("t1", date(2026, 11, 16), "2026-11-16")),
            event("dentist", None),
            event("e2", schedule.event_props("t2", date(2026, 11, 16), "2026-11-16T09:00:00")),
        ], "nextPageToken": ""}
        with gog(json.dumps(payload)):
            assert self.list() == payload["events"]
        with gog(json.dumps(payload)):
            found = schedule.list_marked(EVENTS, schedule.MARKER_FILTER, START, TZ)
        assert found == [
            schedule.MarkedEvent("e1", "t1", "2026-11-16", "2026-11-16", START, END),
            schedule.MarkedEvent("e2", "t2", "2026-11-16", "2026-11-16T09:00:00", START, END),
        ]

    def test_null_events_is_empty_and_junk_entries_are_dropped(self):
        with gog('{"events": null}'):
            assert self.list() == []
        with gog('{"events": [null, "x", {"id": "e1"}]}'):
            assert self.list() == [{"id": "e1"}]

    @pytest.mark.parametrize("stdout", ["", "no events", "[]", "{}", '{"items": []}'])
    def test_unreadable_output_fails_rather_than_looking_empty(self, stdout):
        with gog(stdout), pytest.raises(RuntimeError, match="gog calendar events output"):
            self.list()

    def test_failures(self):
        with gog(stderr="boom", returncode=1), pytest.raises(RuntimeError, match="^boom$"):
            self.list()
        with gog(returncode=1), pytest.raises(RuntimeError, match="^gog calendar events failed$"):
            self.list()
        with patch("subprocess.run", side_effect=FileNotFoundError()), \
             pytest.raises(RuntimeError, match="^gog command not found on PATH$"):
            self.list()
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gog", 30)), \
             pytest.raises(RuntimeError, match="^gog timed out listing events$"):
            self.list()


class TestDelete:
    def test_exact_command(self):
        with gog() as run:
            assert EVENTS.delete("e1") is None
        assert command(run) == [
            "gog", "calendar", "delete", "primary", "e1", "-a", ACCOUNT,
            "--send-updates", "none", "--force", "--no-input",
        ]

    @pytest.mark.parametrize("stderr", [
        "googleapi: Error 404: Not Found, notFound",
        "googleapi: Error 410: Resource has been deleted, deleted",
        "event not found",
        "notFound",
        "HTTP 410",
    ])
    def test_already_gone_is_success(self, stderr):
        with gog(stderr=stderr, returncode=1):
            assert EVENTS.delete("e1") is None

    @pytest.mark.parametrize("stderr", [
        "googleapi: Error 403: Forbidden, forbidden",
        'oauth2: "invalid_grant" "Token has been expired or revoked."',
        "Error 500: backendError",
        "bad id 14042",
    ])
    def test_other_failures_are_raised(self, stderr):
        with gog(stderr=stderr, returncode=1), pytest.raises(RuntimeError) as exc:
            EVENTS.delete("e1")
        assert str(exc.value) == stderr

    def test_missing_gog_is_not_an_event_already_gone(self):
        with patch("subprocess.run", side_effect=FileNotFoundError()), pytest.raises(RuntimeError, match="PATH"):
            EVENTS.delete("e1")
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gog", 30)), \
             pytest.raises(RuntimeError, match="^gog timed out deleting the event$"):
            EVENTS.delete("e1")
