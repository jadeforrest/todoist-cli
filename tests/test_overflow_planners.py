"""`todoist plan` and Todone treat undated tasks in the Inbox's recorded overflow
project as Inbox tasks, and change nothing when none is recorded."""

import sys
from unittest.mock import patch

import pytest

from todoist_cli import cli, overflow, planner
from tests.test_cli import PLAN_BUCKETS, _FixedDateTime, _plan_client, _plan_task
from tests.test_planner import make_config, make_task
from tests.test_todone_core import MONDAY, ids, make_app


@pytest.fixture(autouse=True)
def state_home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


class TestBuildItems:
    TASKS = [make_task(id=p, project_id=p) for p in ("in", "in2", "w")] + [make_task(id="none")]

    def _ids(self, *extra):
        return [i.id for i in planner.build_items(self.TASKS, "in", MONDAY, make_config(), *extra)]

    def test_extra_projects_count_as_the_inbox(self):
        assert self._ids({"in2"}) == ["in", "in2"]

    def test_default_is_the_inbox_alone(self):
        assert self._ids() == self._ids(frozenset()) == ["in"]

    def test_a_far_dated_task_in_an_extra_project_is_still_left_out(self):
        far = make_task(id="far", project_id="in2", due_date="2027-06-01")
        assert planner.build_items([far], "in", MONDAY, make_config(), {"in2"}) == []


def run_plan(tmp_path):
    """The task ids `todoist plan --yes` dates, and the client it used."""
    with patch.dict("os.environ", {"TODOIST_API_TOKEN": "test-token"}), \
         patch("todoist_cli.cli.TodoistClient") as MockClient, \
         patch("todoist_cli.cli.tracker.gog_auth_ok", return_value=True), \
         patch("todoist_cli.cli.tracker.fetch_busy", return_value=[]), \
         patch("todoist_cli.cli.datetime", _FixedDateTime), \
         patch("todoist_cli.cli._PLAN_LOG_DIR", tmp_path):
        client = _plan_client(MockClient, [
            _plan_task("a", "In the Inbox", project_id="inbox-1"),
            _plan_task("b", "Spilled", project_id="in2"),
            _plan_task("c", "Elsewhere", project_id="w"),
        ])
        sys.argv = ["todoist", "plan", "--yes", "--config", str(tmp_path / "nope.toml")]
        cli.main()
    dates = {c.args[0]: c.kwargs["due_date"] for c in client.update_task.call_args_list}
    return dates, client


class TestPlan:
    def test_recorded_overflow_is_planned_like_the_inbox_with_no_extra_call(self, tmp_path):
        overflow.write_state({"inbox-1": "in2", "w": "other"})
        dates, client = run_plan(tmp_path)
        today = PLAN_BUCKETS[0].isoformat()
        assert dates == {"a": today, "b": today}
        assert {c[0] for c in client.method_calls} == {"get_all_open_tasks", "get_projects", "update_task"}

    def test_nothing_recorded_plans_the_inbox_alone(self, tmp_path):
        assert list(run_plan(tmp_path)[0]) == ["a"]

    def test_corrupt_state_warns_and_plans_the_inbox_alone(self, tmp_path, capsys):
        overflow.write_state({})
        overflow.state_path().write_text("{nope")
        assert list(run_plan(tmp_path)[0]) == ["a"]
        assert "WARNING: ignoring the recorded overflow projects" in capsys.readouterr().err


def todone_app():
    app = make_app()
    client = app.services.client
    client.projects.append({"id": "in2", "name": "Inbox 2"})
    base = {"priority": 1, "project_id": "in2", "labels": []}
    client.tasks.update({t["id"]: {**base, **t} for t in [
        {"id": "s1", "content": "Spilled"},
        {"id": "s2", "content": "Spilled, in a section", "section_id": "s"},
        {"id": "s3", "content": "Spilled, dated", "due": {"date": "2026-11-17"}},
        {"id": "s4", "content": "Spilled, deadline", "deadline": {"date": "2026-11-18"}},
    ]})
    return app


class TestTodone:
    def test_undated_overflow_task_is_in_the_inbox_panel_and_planned(self):
        overflow.write_state({"inbox": "in2"})
        app = todone_app()
        snap = app.refresh()
        assert sorted(ids(snap["inbox"])) == ["s1", "t10"]
        # Like a sectioned Inbox task: planned, but in the tray, not the panel.
        assert "s2" in ids(snap["tray"]) and "s1" not in ids(snap["tray"])
        app.propose_plan()
        assert {"t10", "s1", "s2"} <= set(app.draft.original_dates)

    def test_nothing_recorded_leaves_the_snapshot_as_it_was(self):
        app = todone_app()
        snap = app.refresh()
        assert ids(snap["inbox"]) == ["t10"]
        app.propose_plan()
        assert not {"s1", "s2"} & set(app.draft.original_dates)

    def test_the_two_planners_see_the_same_tasks(self):
        overflow.write_state({"inbox": "in2"})
        app = todone_app()
        app.refresh()
        cli_items = planner.build_items(
            app.tasks, "inbox", MONDAY, app.services.config, overflow.recorded_ids("inbox")
        )
        assert app._items() == cli_items

    def test_a_newly_recorded_overflow_is_picked_up_on_refresh(self):
        app = todone_app()
        app.refresh()
        overflow.write_state({"inbox": "in2"})
        assert "s1" in ids(app.refresh()["inbox"])
