"""Overflow projects: the choice, the project-full match, the state file, and
`todoist create --overflow` end to end over a fake HTTP session."""

import json
import os
import re

import pytest
import requests
from hypothesis import given, strategies as st

from todoist_cli import cli, overflow
from todoist_cli.client import TodoistAPIError, TodoistClient, TodoistNetworkError
from todoist_cli.overflow import OverflowProjectError

INBOX = {"id": "in", "name": "Inbox", "inbox_project": True}
WORK = {"id": "w", "name": "Work"}
INBOX_2 = {"id": "in2", "name": "Inbox 2"}
FULL_BODY = '{"error_tag":"MAX_ITEMS_LIMIT_REACHED","error":"Maximum number of items per user project limit reached"}'


@pytest.fixture(autouse=True)
def state_home(tmp_path, monkeypatch):
    # conftest shares one state dir across the session; these tests write to it.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


def record(state):
    overflow.state_path().parent.mkdir(parents=True, exist_ok=True)
    overflow.state_path().write_text(state if isinstance(state, str) else json.dumps(state))


def recorded():
    return json.loads(overflow.state_path().read_text())


class Response:
    def __init__(self, body, status=200):
        self.status_code, self.ok = status, status < 400
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return json.loads(self.text)


class FakeTodoist:
    """A requests.Session stand-in: projects, task counts, and scripted create failures."""

    PAGE = 50

    def __init__(self, projects, counts, failures=()):
        self.headers = {}
        self.projects = [dict(p) for p in projects]
        # Every third task is a subtask, so a count that skips subtasks is wrong.
        self.tasks = {
            pid: [{"id": f"{pid}-{i}", "project_id": pid, "parent_id": f"{pid}-0" if i % 3 else None}
                  for i in range(n)]
            for pid, n in counts.items()
        }
        self.failures = list(failures)  # consumed by successive POST /tasks
        self.calls = []
        self.created = []

    def posts(self, path):
        return [payload for method, p, payload in self.calls if (method, p) == ("POST", path)]

    def get(self, url, params=None):
        path = url.removeprefix(TodoistClient.BASE_URL)
        self.calls.append(("GET", path, params))
        if path == "/projects":
            return Response({"results": self.projects, "next_cursor": None})
        assert path == "/tasks"
        start = int(params.get("cursor", 0))
        tasks = self.tasks.get(params["project_id"], [])
        more = start + self.PAGE < len(tasks)
        return Response({"results": tasks[start:start + self.PAGE],
                         "next_cursor": str(start + self.PAGE) if more else None})

    def post(self, url, json=None):
        path = url.removeprefix(TodoistClient.BASE_URL)
        self.calls.append(("POST", path, json))
        if path == "/projects":
            project = {"id": f"new{len(self.projects)}", "name": json["name"]}
            self.projects.append(project)
            return Response(project)
        assert path == "/tasks"
        failure = self.failures.pop(0) if self.failures else None
        if isinstance(failure, Exception):
            raise failure
        if failure is not None:
            return failure
        self.created.append(json["project_id"])
        return Response({"id": "t1", "content": json["content"], "project_id": json["project_id"]})


def create(session, project_id=None):
    client = TodoistClient("t", session=session)
    return overflow.create_task(client, project_id, lambda pid: client.create_task("x", project_id=pid))


# ---------------------------------------------------------------------------
# The choice
# ---------------------------------------------------------------------------

counts = st.integers(0, 600) | st.sampled_from([279, 280, 281, 300])


class TestChooseProject:
    @given(counts, counts)
    def test_target_then_overflow_then_error(self, target, spill):
        def choose():
            return overflow.choose_project("a", target, "b", spill)

        if target < 280:
            assert choose() == "a"
        elif spill < 280:
            assert choose() == "b"
        else:
            with pytest.raises(OverflowProjectError):
                choose()

    @given(counts, counts)
    def test_without_an_overflow_project_only_the_target_is_possible(self, target, spill):
        if target < 280:
            assert overflow.choose_project("a", target, None, spill) == "a"
        else:
            with pytest.raises(OverflowProjectError):
                overflow.choose_project("a", target, None, spill)

    def test_cutoff(self):
        assert (overflow.FULL_AT, overflow.PROJECT_LIMIT) == (280, 300)


# ---------------------------------------------------------------------------
# The project-full error
# ---------------------------------------------------------------------------


class TestIsProjectFullError:
    @pytest.mark.parametrize("status", [400, 403, 499])
    @pytest.mark.parametrize("body", [
        FULL_BODY,
        '{"error_tag":"MAX_ITEMS_LIMIT_REACHED"}',
        "Maximum number of items per user project limit reached",
        "Maximum number of active tasks in this project reached",
        "Task limit reached for this project",
        "This project has reached its task limit",
        "project is over the item limit",
    ])
    def test_matches(self, status, body):
        assert overflow.is_project_full_error(TodoistAPIError("x", status=status, body=body)) is True

    @pytest.mark.parametrize("status", [None, 200, 399, 429, 500, 503])
    def test_other_statuses_never_match(self, status):
        assert overflow.is_project_full_error(TodoistAPIError("x", status=status, body=FULL_BODY)) is False

    @pytest.mark.parametrize("body", [
        None,
        "",
        "Forbidden",
        "Project not found",
        "Invalid argument value: project_id",
        "Maximum number of projects reached",
        "Maximum number of sections per project limit reached",
        "Maximum number of labels per item, project",
        "Rate limit reached",
        "Task limit reached",
        "Subtask limit reached for this project",
        '{"error":"Task limit reached","field":"project"}',
        "XMAX_ITEMS_LIMIT_REACHED_TODAY",
    ])
    def test_other_bodies_do_not_match(self, body):
        assert overflow.is_project_full_error(TodoistAPIError("x", status=403, body=body)) is False

    def test_the_message_alone_is_not_enough(self):
        assert overflow.is_project_full_error(TodoistAPIError(FULL_BODY)) is False
        assert overflow.is_project_full_error(TodoistNetworkError(FULL_BODY)) is False

    @given(st.integers(400, 499), st.text())
    def test_never_matches_text_naming_no_limit(self, status, body):
        if "limit" not in body.lower() and "maximum" not in body.lower():
            assert not overflow.is_project_full_error(TodoistAPIError("x", status=status, body=body))


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


class TestState:
    def test_path_follows_the_environment_at_call_time(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "elsewhere"))
        assert overflow.state_path() == tmp_path / "elsewhere" / "todoist-cli" / "overflow.json"

    def test_missing_file_is_silently_empty(self, capsys):
        assert overflow.read_state() == {}
        assert capsys.readouterr().err == ""

    @given(st.dictionaries(st.text(), st.text()))
    def test_round_trip_leaves_no_temp_file(self, state):
        overflow.write_state(state)
        assert overflow.read_state() == state
        assert os.listdir(overflow.state_path().parent) == ["overflow.json"]

    @pytest.mark.parametrize("text", ["", "{", "[]", '"in2"', '{"in": 5}', '{"in": null}', '{"a": "b", "in": []}'])
    def test_corrupt_file_warns_and_is_empty(self, text, capsys):
        record(text)
        assert overflow.read_state() == {}
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.startswith("WARNING: ignoring the recorded overflow projects in ")
        assert str(overflow.state_path()) in captured.err

    @given(st.binary())
    def test_no_file_content_crashes_the_reader(self, raw):
        overflow.state_path().parent.mkdir(parents=True, exist_ok=True)
        overflow.state_path().write_bytes(raw)
        assert isinstance(overflow.read_state(), dict)

    def test_unreadable_path_warns(self, capsys):
        overflow.state_path().mkdir(parents=True)
        assert overflow.read_state() == {}
        assert "WARNING" in capsys.readouterr().err

    def test_a_failed_replace_keeps_the_old_file_and_cleans_up(self, monkeypatch):
        overflow.write_state({"in": "in2"})

        def fail(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(overflow.os, "replace", fail)
        with pytest.raises(OSError, match="disk full"):
            overflow.write_state({"in": "other"})
        assert recorded() == {"in": "in2"}
        assert os.listdir(overflow.state_path().parent) == ["overflow.json"]

    def test_recorded_ids(self):
        assert overflow.recorded_ids("in") == frozenset()
        overflow.write_state({"in": "in2", "w": "w2"})
        assert overflow.recorded_ids("in") == {"in2"}
        assert overflow.recorded_ids("other") == frozenset()
        assert overflow.recorded_ids(None) == frozenset()


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------


class TestCreateTask:
    def test_279_creates_in_the_target(self, capsys):
        session = FakeTodoist([WORK, INBOX], {"in": 279})
        assert create(session)["project_id"] == "in"
        assert session.created == ["in"]
        assert session.posts("/projects") == []
        assert not overflow.state_path().exists()
        assert capsys.readouterr().err == ""

    def test_280_creates_in_the_overflow_project(self, capsys):
        session = FakeTodoist([INBOX, WORK, INBOX_2], {"in": 280, "in2": 279})
        assert create(session)["project_id"] == "in2"
        assert session.created == ["in2"]
        assert capsys.readouterr().err == "NOTE: 'Inbox' is full; using 'Inbox 2'.\n"

    def test_every_page_is_counted(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280})
        create(session)
        pages = [p for m, path, p in session.calls if path == "/tasks" and m == "GET" and p["project_id"] == "in"]
        assert [p.get("cursor") for p in pages] == [None, "50", "100", "150", "200", "250"]

    def test_target_is_the_given_project(self):
        session = FakeTodoist([INBOX, WORK], {"in": 280, "w": 3})
        assert create(session, "w")["project_id"] == "w"

    def test_missing_overflow_is_created_recorded_and_found_after_a_rename(self):
        session = FakeTodoist([INBOX, WORK], {"in": 280})
        create(session)
        assert session.posts("/projects") == [{"name": "Inbox 2"}]
        assert session.created == ["new2"]
        assert recorded() == {"in": "new2"}

        session.projects[-1]["name"] = "Someday"
        create(session)
        assert len(session.posts("/projects")) == 1
        assert session.created == ["new2", "new2"]

    def test_the_recorded_id_wins_over_the_name(self):
        record({"in": "w"})
        session = FakeTodoist([INBOX, INBOX_2, WORK], {"in": 280})
        create(session)
        assert session.created == ["w"]

    def test_a_stale_id_falls_back_to_the_name_and_keeps_other_entries(self):
        record({"in": "gone", "w": "w2"})
        session = FakeTodoist([INBOX, WORK, INBOX_2], {"in": 280})
        create(session)
        assert session.created == ["in2"]
        assert session.posts("/projects") == []
        assert recorded() == {"in": "in2", "w": "w2"}

    def test_a_stale_id_with_no_matching_name_creates_a_project(self):
        record({"in": "gone"})
        # Close, but not exactly "Inbox 2".
        near = [{"id": "a", "name": "inbox 2"}, {"id": "b", "name": "Inbox 22"}, {"id": "c", "name": "Inbox"}]
        session = FakeTodoist([INBOX, *near], {"in": 280})
        create(session)
        assert session.posts("/projects") == [{"name": "Inbox 2"}]
        assert recorded() == {"in": "new4"}

    @pytest.mark.parametrize("projects, new", [([INBOX, INBOX_2], 0), ([INBOX, WORK], 1)])
    def test_a_corrupt_state_file_falls_back_to_the_name(self, projects, new, capsys):
        record("{nope")
        session = FakeTodoist(projects, {"in": 280})
        create(session)
        assert len(session.posts("/projects")) == new
        assert session.created == [recorded()["in"]]
        assert "WARNING: ignoring the recorded overflow projects" in capsys.readouterr().err

    def test_the_target_is_never_its_own_overflow(self):
        record({"in": "in"})
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280})
        create(session)
        assert session.created == ["in2"]
        assert recorded() == {"in": "in2"}

    def test_an_unwritable_state_file_still_creates_the_task(self, monkeypatch, capsys):
        def fail(state):
            raise OSError("read-only")

        monkeypatch.setattr(overflow, "write_state", fail)
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280})
        create(session)
        assert session.created == ["in2"]
        assert "WARNING: could not record 'Inbox 2'" in capsys.readouterr().err

    def test_both_full_names_both_and_creates_nothing(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 291, "in2": 280})
        with pytest.raises(OverflowProjectError) as info:
            create(session)
        assert str(info.value) == (
            "'Inbox' and its overflow project 'Inbox 2' are both full "
            "(291 and 280 active tasks; the cutoff is 280); no task was created"
        )
        assert session.posts("/tasks") == [] and session.posts("/projects") == []

    def test_a_recorded_overflow_with_room_is_an_ordinary_target(self):
        record({"in": "in2"})
        session = FakeTodoist([INBOX, INBOX_2], {"in2": 279})
        create(session, "in2")
        assert session.created == ["in2"]

    def test_a_full_recorded_overflow_gets_no_overflow_of_its_own(self):
        record({"in": "in2"})
        session = FakeTodoist([INBOX, INBOX_2], {"in2": 280})
        with pytest.raises(OverflowProjectError, match=re.escape("'Inbox 2' is full (280 active tasks)")):
            create(session, "in2")
        assert session.posts("/tasks") == [] and session.posts("/projects") == []

    def test_unknown_project_creates_nothing(self):
        session = FakeTodoist([INBOX], {})
        with pytest.raises(OverflowProjectError, match="^no project with id zz; no task was created$"):
            create(session, "zz")
        assert [c[:2] for c in session.calls] == [("GET", "/projects")]

    def test_no_inbox_creates_nothing(self):
        session = FakeTodoist([WORK], {})
        with pytest.raises(OverflowProjectError, match="^couldn't find the Inbox among your projects; no task"):
            create(session)
        assert session.posts("/tasks") == []


class TestRetry:
    def test_project_full_retries_once_in_the_overflow_project(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 100, "in2": 279}, [Response(FULL_BODY, 403)])
        assert create(session)["project_id"] == "in2"
        assert [p["project_id"] for p in session.posts("/tasks")] == ["in", "in2"]

    def test_the_retry_applies_the_same_cutoff(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 100, "in2": 280}, [Response(FULL_BODY, 403)])
        with pytest.raises(OverflowProjectError, match="both full"):
            create(session)
        assert [p["project_id"] for p in session.posts("/tasks")] == ["in"]

    def test_a_failed_retry_is_not_retried(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 1}, [Response(FULL_BODY, 403)] * 3)
        with pytest.raises(TodoistAPIError):
            create(session)
        assert [p["project_id"] for p in session.posts("/tasks")] == ["in", "in2"]

    def test_a_failed_create_in_the_overflow_project_is_not_retried(self):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280}, [Response(FULL_BODY, 403)] * 2)
        with pytest.raises(TodoistAPIError):
            create(session)
        assert [p["project_id"] for p in session.posts("/tasks")] == ["in2"]

    def test_a_recorded_overflow_as_target_is_not_retried(self):
        record({"in": "in2"})
        session = FakeTodoist([INBOX, INBOX_2], {}, [Response(FULL_BODY, 403)] * 2)
        with pytest.raises(TodoistAPIError):
            create(session, "in2")
        assert len(session.posts("/tasks")) == 1 and session.posts("/projects") == []

    @pytest.mark.parametrize("failure", [
        Response(FULL_BODY, 429),
        Response("Invalid due date", 400),
        Response(FULL_BODY, 500),
        requests.exceptions.ReadTimeout(FULL_BODY),
    ])
    def test_nothing_else_is_retried(self, failure):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 1}, [failure])
        with pytest.raises(TodoistAPIError):
            create(session)
        assert len(session.posts("/tasks")) == 1 and session.posts("/projects") == []


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def run(session, monkeypatch, *argv):
    """Run `todoist ARGV` over a real client on the fake session; return the exit code."""
    monkeypatch.setenv("TODOIST_API_TOKEN", "t")
    monkeypatch.setattr(cli, "TodoistClient", lambda token: TodoistClient(token, session=session))
    monkeypatch.setattr("sys.argv", ["todoist", *argv])
    try:
        cli.main()
    except SystemExit as exc:
        return exc.code
    return 0


class TestCreateCommand:
    def test_overflow_flag_spills_and_keeps_the_other_fields(self, monkeypatch, capsys):
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280})
        argv = ["create", "x", "--overflow", "-d", "note", "-l", "a,b", "--due", "tomorrow",
                "--deadline", "2026-12-31", "--priority", "1", "--duration", "30m"]
        assert run(session, monkeypatch, *argv) == 0
        assert session.posts("/tasks") == [{
            "content": "x", "description": "note", "project_id": "in2", "labels": ["a", "b"],
            "due_string": "tomorrow", "deadline_date": "2026-12-31", "priority": 4,
            "duration": 30, "duration_unit": "minute",
        }]
        assert capsys.readouterr().out.startswith("Created task: t1\n")

    def test_without_the_flag_only_the_create_is_sent(self, monkeypatch, capsys):
        class Plain(FakeTodoist):
            def post(self, url, json=None):
                self.calls.append(("POST", url.removeprefix(TodoistClient.BASE_URL), json))
                return Response({"id": "t1", "content": "x"})

        session = Plain([INBOX, INBOX_2], {"in": 300})
        assert run(session, monkeypatch, "create", "x") == 0
        assert run(session, monkeypatch, "create", "x", "-p", "w") == 0
        assert session.calls == [
            ("POST", "/tasks", {"content": "x"}),
            ("POST", "/tasks", {"content": "x", "project_id": "w"}),
        ]
        text = "Created task: t1\n  Content:  x\n  URL:      https://app.todoist.com/app/task/t1\n"
        assert capsys.readouterr() == (text * 2, "")

    def test_without_the_flag_a_full_project_is_just_an_error(self, monkeypatch, capsys):
        session = FakeTodoist([INBOX, INBOX_2], {}, [Response(FULL_BODY, 403)])
        assert run(session, monkeypatch, "create", "x") == 1
        assert len(session.calls) == 1
        assert capsys.readouterr() == ("", f"ERROR: Todoist API error 403 on POST /tasks: {FULL_BODY}\n")

    @pytest.mark.parametrize("state, tasks, argv, message", [
        ({}, {"in": 280, "in2": 280}, [], "'Inbox' and its overflow project 'Inbox 2' are both full"),
        ({"in": "in2"}, {"in2": 280}, ["-p", "in2"], "'Inbox 2' is full"),
        ({}, {}, ["-p", "zz"], "no project with id zz"),
    ])
    def test_nowhere_to_put_it_exits_1_and_creates_nothing(self, state, tasks, argv, message, monkeypatch, capsys):
        record(state)
        session = FakeTodoist([INBOX, INBOX_2], tasks)
        assert run(session, monkeypatch, "create", "x", "--overflow", *argv) == 1
        assert not [c for c in session.calls if c[0] == "POST"]
        out, err = capsys.readouterr()
        assert out == "" and err.startswith(f"ERROR: {message}")

    @pytest.mark.parametrize("failure", [
        Response(FULL_BODY, 429), Response("Invalid due date", 400), requests.exceptions.ReadTimeout("slow"),
    ])
    def test_other_failures_exit_1_without_a_retry(self, failure, monkeypatch, capsys):
        session = FakeTodoist([INBOX, INBOX_2], {}, [failure])
        assert run(session, monkeypatch, "create", "x", "--overflow") == 1
        assert len(session.posts("/tasks")) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("ERROR: ")
