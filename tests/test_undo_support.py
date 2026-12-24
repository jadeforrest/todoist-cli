"""What gmail-reader's undo needs from the CLI: ids as JSON, comment-delete, --clear-deadline."""

import json
from unittest.mock import MagicMock

import pytest

from todoist_cli import cli, overflow
from todoist_cli.client import TodoistAPIError, TodoistClient, TodoistNetworkError
from tests.test_overflow import INBOX, INBOX_2, FakeTodoist, run
from tests.test_cli import _run_cli

TASK = {"id": "t1", "content": "Buy milk", "project_id": "p1", "description": "2%", "labels": []}


@pytest.fixture(autouse=True)
def state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def run_failing(argv, setup):
    """Run a command expected to exit; return (exit code, the mocked client)."""
    clients = []
    with pytest.raises(SystemExit) as info:
        _run_cli(argv, lambda c: (clients.append(c), setup(c)))
    return info.value.code, clients[0]


class TestCreateJson:
    def test_prints_one_object_and_nothing_else(self, capsys):
        _run_cli(["create", "Buy milk", "--json"], lambda c: setattr(c.create_task, "return_value", TASK))
        out, err = capsys.readouterr()
        assert out == '{"id": "t1", "project_id": "p1", "description": "2%"}\n'
        assert err == ""

    @pytest.mark.parametrize("extra", [{}, {"description": None}])
    def test_no_description_is_an_empty_string(self, extra, capsys):
        task = {"id": "t1", "project_id": "p1", **extra}
        _run_cli(["create", "x", "--json"], lambda c: setattr(c.create_task, "return_value", task))
        assert json.loads(capsys.readouterr().out)["description"] == ""

    def test_a_redirected_create_reports_the_overflow_project(self, monkeypatch, capsys):
        overflow.write_state({})
        overflow.state_path().write_text("{nope")  # its warning must not reach stdout
        session = FakeTodoist([INBOX, INBOX_2], {"in": 280})
        assert run(session, monkeypatch, "create", "x", "--overflow", "--json") == 0
        out, err = capsys.readouterr()
        assert json.loads(out) == {"id": "t1", "project_id": "in2", "description": ""}
        assert len(out.splitlines()) == 1
        assert "WARNING" in err

    @pytest.mark.parametrize("argv", [[], ["--overflow"]])
    def test_failure_prints_nothing_on_stdout(self, argv, monkeypatch, capsys):
        from tests.test_overflow import Response

        session = FakeTodoist([INBOX], {}, [Response("no", 400)])
        assert run(session, monkeypatch, "create", "x", "--json", *argv) == 1
        out, err = capsys.readouterr()
        assert out == "" and err.startswith("ERROR: ")


class TestCommentJson:
    def test_prints_the_comments_id_and_the_tasks_fields(self, capsys):
        def setup(c):
            c.get_task.return_value = TASK
            c.add_comment.return_value = {"id": "c9"}

        client = _run_cli(["comment", "t1", "hi", "--json"], setup)
        assert [c[0] for c in client.method_calls] == ["get_task", "add_comment"]
        client.get_task.assert_called_once_with("t1")
        client.add_comment.assert_called_once_with("t1", "hi")
        assert capsys.readouterr() == ('{"id": "c9", "project_id": "p1", "description": "2%"}\n', "")

    def test_without_json_the_task_is_not_fetched(self, capsys):
        client = _run_cli(["comment", "t1", "hi"], lambda c: setattr(c.add_comment, "return_value", {"id": "c9"}))
        assert [c[0] for c in client.method_calls] == ["add_comment"]
        assert capsys.readouterr() == ("Added comment c9 to task t1\n", "")

    def test_a_failed_lookup_posts_nothing(self, capsys):
        code, client = run_failing(
            ["comment", "t1", "hi", "--json"],
            lambda c: setattr(c.get_task, "side_effect", TodoistAPIError("404")),
        )
        assert code == 1
        client.add_comment.assert_not_called()
        assert capsys.readouterr() == ("", "ERROR: 404\n")

    def test_a_failed_post_prints_nothing_on_stdout(self, capsys):
        def setup(c):
            c.get_task.return_value = TASK
            c.add_comment.side_effect = TodoistAPIError("500")

        assert run_failing(["comment", "t1", "hi", "--json"], setup)[0] == 1
        assert capsys.readouterr() == ("", "ERROR: 500\n")


def http_session(task):
    """A session whose GETs and POSTs all succeed, returning `task`."""
    session = MagicMock()
    for method in (session.get, session.post):
        method.return_value.ok = True
        method.return_value.json.return_value = task
    return session


class TestClearDeadline:
    def test_alone_sends_a_null_deadline(self, monkeypatch, capsys):
        session = http_session(TASK)
        assert run(session, monkeypatch, "update", "t1", "--clear-deadline") == 0
        session.post.assert_called_once_with(
            f"{TodoistClient.BASE_URL}/tasks/t1", json={"deadline_date": None}
        )
        assert capsys.readouterr().out.startswith("Updated task: t1\n")

    def test_combines_with_other_fields(self, monkeypatch):
        session = http_session(TASK)
        assert run(session, monkeypatch, "update", "t1", "--clear-deadline", "--content", "New") == 0
        assert session.post.call_args.kwargs["json"] == {"content": "New", "deadline_date": None}

    def test_with_a_deadline_is_a_usage_error(self, monkeypatch, capsys):
        session = http_session(TASK)
        argv = ["update", "t1", "--clear-deadline", "--deadline", "2026-12-31"]
        assert run(session, monkeypatch, *argv) == 2
        session.post.assert_not_called()
        assert "not allowed with argument" in capsys.readouterr().err

    def test_an_occurrence_move_alone_sends_no_empty_update(self, monkeypatch):
        recurring = {**TASK, "due": {"date": "2026-12-03", "string": "every! 7 days", "is_recurring": True}}
        client = MagicMock()
        client.get_task.return_value = recurring
        monkeypatch.setenv("TODOIST_API_TOKEN", "t")
        monkeypatch.setattr(cli, "TodoistClient", lambda token: client)
        monkeypatch.setattr("sys.argv", ["todoist", "update", "t1", "--due", "2099-12-07"])
        cli.main()
        client.update_task.assert_not_called()
        client.reschedule_recurring.assert_called_once_with("t1", "2099-12-07", "every! 7 days")


class TestCommentDelete:
    def test_sends_one_delete_for_that_comment(self, monkeypatch, capsys):
        session = MagicMock()
        session.delete.return_value.ok = True
        assert run(session, monkeypatch, "comment-delete", "c9") == 0
        session.delete.assert_called_once_with(f"{TodoistClient.BASE_URL}/comments/c9")
        session.get.assert_not_called()
        session.post.assert_not_called()
        assert capsys.readouterr() == ("Deleted comment: c9\n", "")

    @pytest.mark.parametrize("error, hint", [
        (TodoistAPIError("gone", status=404), "It may already be deleted.\n"),
        (TodoistAPIError("no", status=403), ""),
        (TodoistNetworkError("no"), ""),
    ])
    def test_an_error_exits_1_with_a_message(self, error, hint, capsys):
        code, _ = run_failing(
            ["comment-delete", "c9"], lambda c: setattr(c.delete_comment, "side_effect", error)
        )
        assert code == 1
        assert capsys.readouterr() == ("", f"ERROR: could not delete comment c9: {error}\n{hint}")
