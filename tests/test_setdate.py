"""@setdate: an undated task gets its first due date from the plan, which removes the label."""

import re
import sys
from datetime import date, timedelta
from unittest.mock import MagicMock, call, patch

import pytest
from hypothesis import given, strategies as st

from todoist_cli import cli, planner
from todoist_cli.client import TodoistAPIError
from tests.test_cli import _FixedDateTime, _fully_booked, _interactive, _plan_client
from tests.test_planner import make_config, make_task
from tests.test_todone_core import _find, make_app

TODAY = date(2026, 12, 17)  # a Thursday
FRI, SAT = date(2026, 12, 18), date(2026, 12, 19)
MON, TUE, WED, THU = (date(2026, 12, d) for d in (21, 22, 23, 24))


def setdate_task(id="s1", labels=("setdate",), project_id="work", **kw):
    return make_task(id=id, project_id=project_id, **kw) | {"labels": list(labels)}


def build(tasks, horizon=7, opt_in=True, **config):
    cfg = make_config(horizon_days=horizon, **config)
    buckets = planner.plan_buckets(TODAY, cfg) if opt_in else ()
    return planner.build_items(tasks, "inbox", TODAY, cfg, setdate_buckets=buckets)


class TestRule:
    def test_undated_task_outside_the_inbox_is_due_on_the_last_day(self):
        (it,) = build([setdate_task()])
        assert (it.due_date, it.setdate, it.todoist_due) == (THU, True, None)
        assert it.date_writable

    def test_it_ranks_as_a_dated_task(self):
        (it,) = build([setdate_task(priority=2)])
        assert (it.priority, it.effective_priority) == (3, 2)

    def test_without_opting_in_nothing_changes(self):
        assert build([setdate_task()], opt_in=False) == []
        (it,) = build([setdate_task(project_id="inbox")], opt_in=False)
        assert (it.due_date, it.setdate) == (None, False)

    @pytest.mark.parametrize("label", ["SetDate", "SETDATE"])
    def test_label_case_is_ignored(self, label):
        (it,) = build([setdate_task(labels=[label])])
        assert it.setdate and it.due_date == THU

    @pytest.mark.parametrize("labels", [[], ["setdates"], ["date"]])
    def test_other_labels_do_not_qualify(self, labels):
        assert build([setdate_task(labels=labels)]) == []

    @pytest.mark.parametrize("labels, expected", [(["setdate"], FRI), (["setdate", "personal"], SAT)])
    def test_window_ending_on_a_weekend(self, labels, expected):
        (it,) = build([setdate_task(labels=labels)], horizon=2)
        assert it.due_date == expected

    @pytest.mark.parametrize("deadline, expected", [
        ("2026-12-22", TUE),
        ("2026-12-20", FRI),  # a Sunday: the last working day before it
        ("2026-12-24", THU),
        ("2027-03-01", THU),  # past the window and the eligibility limit
        ("2026-12-01", TODAY),  # missed: the soonest it can still be done
    ])
    def test_deadline_caps_the_date(self, deadline, expected):
        (it,) = build([setdate_task(deadline=deadline)])
        assert (it.due_date, it.setdate) == (expected, True)

    def test_dated_task_is_untouched(self):
        dated = setdate_task(due_date="2026-12-18")
        assert build([dated]) == build([dated], opt_in=False)
        (it,) = build([dated])
        assert (it.due_date, it.todoist_due, it.setdate) == (FRI, FRI, False)

    def test_far_dated_task_stays_out(self):
        assert build([setdate_task(due_date="2027-03-01")]) == []

    def test_crm_task_does_not_qualify(self):
        assert build([setdate_task(labels=["setdate", "crm-todos"])]) == []

    def test_undated_fixed_task_is_not_pinned(self):
        (it,) = build([setdate_task(labels=["fixed", "setdate"])])
        assert it.setdate and not it.pinned and it.date_writable

    def test_no_usable_day_leaves_the_task_alone(self):
        cfg = make_config()
        task = setdate_task(project_id="inbox")
        (it,) = planner.build_items([task], "inbox", TODAY, cfg, setdate_buckets=[SAT])
        assert (it.due_date, it.setdate) == (None, False)

    def test_window_longer_than_the_eligibility_limit(self):
        (it,) = build([setdate_task()], horizon=7, eligibility_days=3)
        assert it.due_date == THU

    @given(st.lists(st.tuples(
        st.sets(st.sampled_from(["setdate", "SetDate", "fixed", "personal", "crm-todos", "x"])),
        st.none() | st.integers(-10, 30), st.none() | st.integers(-10, 30), st.sampled_from(["inbox", "work"]),
    ), max_size=6))
    def test_only_undated_labelled_tasks_change(self, specs):
        def day(n):
            return None if n is None else (TODAY + timedelta(days=n)).isoformat()

        tasks = [setdate_task(id=str(i), labels=labels, due_date=day(due), deadline=day(deadline), project_id=project)
                 for i, (labels, due, deadline, project) in enumerate(specs)]
        marked = {str(i) for i, (labels, due, _dl, _p) in enumerate(specs)
                  if labels & {"setdate", "SetDate"} and due is None and "crm-todos" not in labels}
        items = build(tasks)
        assert {i.id for i in items if i.setdate} == marked
        assert [i for i in items if not i.setdate] == [i for i in build(tasks, opt_in=False) if i.id not in marked]
        for it in items:
            if it.setdate:
                assert TODAY <= it.due_date <= THU
                assert it.personal or not planner.is_weekend(it.due_date)
                assert it.deadline is None or it.deadline < TODAY or it.due_date <= it.deadline


class TestMovedOutOfView:
    def _moved(self, task):
        items = build([task])
        buckets = planner.plan_buckets(TODAY, make_config())
        return planner.moved_out_of_view(items, planner.pack(items, {d: 0 for d in buckets}), buckets)

    def test_a_provisional_date_is_not_reported_as_missed(self):
        assert self._moved(setdate_task()) == []

    def test_a_deadline_is_still_reported(self):
        (moved,) = self._moved(setdate_task(deadline="2026-12-22"))
        assert (moved.original, moved.original_kind) == (TUE, "deadline")


def apply(tasks, capacity=300, full=(), update_error=None):
    """Plan `tasks` as both planners do and apply it; returns (client, result, final dates, counts)."""
    buckets = planner.plan_buckets(TODAY, make_config())
    items = build(tasks)
    result = planner.pack(items, {d: 0 if d in full else capacity for d in buckets})
    final = planner.park_unplaced_dates(planner.earliest_scheduled_dates(result, buckets), items, TODAY, buckets)
    changes = cli._pending_label_changes(
        items, {i.id for i in result.at_risk}, {t["id"]: t["labels"] for t in tasks}, final
    )
    client = MagicMock()
    client.update_task.side_effect = update_error
    return client, result, final, cli._apply_plan(client, items, final, changes)


class TestApply:
    def test_provisional_date_is_written_and_only_that_label_removed(self):
        client, _, final, counts = apply([setdate_task(labels=["work", "SetDate", "x"], priority=3)])
        assert final == {"s1": THU}
        # The whole call: priority and the other fields aren't sent, so Todoist keeps them.
        assert client.mock_calls == [call.update_task("s1", due_date="2026-12-24", labels=["work", "x"])]
        assert counts == (1, 0, 1, 0, 1)

    def test_only_label_leaves_an_empty_list(self):
        client, *_ = apply([setdate_task()])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-24", labels=[])

    def test_full_last_day_gets_the_earlier_date_the_plan_chose(self):
        client, *_ = apply([setdate_task()], full=[THU])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-23", labels=[])

    def test_split_task_gets_its_first_day(self):
        client, *_ = apply([setdate_task(content="Big 8h")])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-23", labels=[])

    def test_no_room_goes_past_the_window_with_atrisk_in_one_update(self):
        client, result, *_ = apply([setdate_task(labels=["setdate", "x"])], capacity=0)
        assert [i.id for i in result.at_risk] == ["s1"]
        assert client.mock_calls == [call.update_task("s1", due_date="2026-12-25", labels=["x", "atrisk"])]

    def test_no_room_with_a_deadline_stays_on_time(self):
        client, *_ = apply([setdate_task(deadline="2026-12-22")], capacity=0)
        client.update_task.assert_called_once_with("s1", due_date="2026-12-22", labels=["atrisk"])

    def test_stale_atrisk_goes_in_the_same_update(self):
        client, *_ = apply([setdate_task(labels=["atrisk", "setdate", "x"])])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-24", labels=["x"])

    def test_undated_fixed_task_is_written(self):
        client, *_ = apply([setdate_task(labels=["fixed", "setdate"])])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-24", labels=["fixed"])

    @pytest.mark.parametrize("capacity", [300, 0])  # 0: an atrisk change is pending too
    def test_failed_update_is_reported_and_not_followed_by_a_label_write(self, capacity, capsys):
        client, _, _, counts = apply([setdate_task()], capacity=capacity, update_error=TodoistAPIError("boom"))
        assert client.update_task.call_count == 1
        assert counts == (0, 0, 0, 1, 1)
        assert "could not update s1: boom" in capsys.readouterr().err

    def test_dated_and_crm_tasks_keep_their_labels_and_dates(self):
        client, *_ = apply([
            setdate_task("dated", due_date="2026-12-18"),
            setdate_task("crm", labels=["setdate", "crm-todos"], project_id="inbox"),
        ])
        client.update_task.assert_not_called()

    def test_dated_task_label_survives_an_atrisk_change(self):
        client, *_ = apply([setdate_task(due_date="2026-12-24")], capacity=0)
        assert client.mock_calls == [
            call.update_task("s1", due_date="2026-12-25"),
            call.update_task("s1", labels=["setdate", "atrisk"]),
        ]

    def test_task_without_a_final_date_gets_no_write(self):
        items = build([setdate_task()])
        changes = cli._pending_label_changes(items, {"s1"}, {"s1": ["setdate"]}, {})
        assert changes == []
        client = MagicMock()
        assert cli._apply_plan(client, items, {}, changes) == (0, 1, 0, 0, 0)
        client.update_task.assert_not_called()

    def test_missing_label_entry_leaves_the_labels_alone(self):
        client = MagicMock()
        counts = cli._apply_plan(client, build([setdate_task()]), {"s1": THU}, [])
        client.update_task.assert_called_once_with("s1", due_date="2026-12-24", labels=None)
        assert counts == (1, 0, 0, 0, 1)

    def test_plan_log_has_no_old_due_date(self, tmp_path):
        items = build([setdate_task(content="Call Pat")])
        changes = cli._pending_label_changes(items, set(), {"s1": ["setdate", "x"]}, {"s1": THU})
        with patch("todoist_cli.cli._PLAN_LOG_DIR", tmp_path):
            path = cli._write_plan_log({"s1": THU}, {"s1": items[0]}, changes, {"s1": ["setdate", "x"]})
        lines = path.read_text().splitlines()
        assert "s1\t2026-12-24\t-\tCall Pat" in lines
        assert 'LABELS\ts1\t["setdate", "x"]\t["x"]\tCall Pat' in lines


def run_plan(tmp_path, tasks, *flags, choices=("y",), edit=None, busy=()):
    """Run `todoist plan` in a terminal on Tue Jul 28 2026 (window: through Tue Aug 4).

    `edit` maps the editor's text to the saved text. Returns (client, exit code).
    """
    stdin_p, stdout_p = _interactive()
    with patch.dict("os.environ", {"TODOIST_API_TOKEN": "test-token"}), \
         patch("todoist_cli.cli.TodoistClient") as MockClient, \
         patch("todoist_cli.cli.tracker.gog_auth_ok", return_value=True), \
         patch("todoist_cli.cli.tracker.fetch_busy", return_value=list(busy)), \
         patch("todoist_cli.cli.tracker.open_in_editor", side_effect=edit), \
         patch("todoist_cli.cli.datetime", _FixedDateTime), \
         patch("todoist_cli.cli._PLAN_LOG_DIR", tmp_path), \
         patch("builtins.input", side_effect=["", *choices]), \
         stdin_p, stdout_p:
        client = _plan_client(MockClient, tasks)
        sys.argv = ["todoist", "plan", *flags, "--config", str(tmp_path / "nope.toml")]
        try:
            cli.main()
            code = 0
        except SystemExit as exc:
            code = exc.code
    return client, code


def redate(value):
    """An editor session that sets task s1's date column to `value`."""
    return lambda text: re.sub(r"(?m)^s1\t[^\t]+", f"s1\t{value}", text)


class TestPlanCommand:
    TASK = setdate_task(content="Call Pat", labels=["setdate", "x"])

    def test_names_the_task_and_date_writes_once_and_logs_no_old_date(self, tmp_path, capsys):
        client, code = run_plan(tmp_path, [self.TASK])
        assert code == 0
        client.update_task.assert_called_once_with("s1", due_date="2026-08-04", labels=["x"])
        out = capsys.readouterr().out
        assert "Initial due dates ('setdate' is removed):\n   Call Pat -> Aug 4\n" in out
        assert "P4 Call Pat 30m (Aug 4)\n" in out
        (log,) = tmp_path.glob("plan-*.txt")
        assert "s1\t2026-08-04\t-\tCall Pat" in log.read_text().splitlines()

    def test_no_section_without_a_setdate_task(self, tmp_path, capsys):
        run_plan(tmp_path, [setdate_task(labels=[], due_date="2026-07-29")])
        assert "Initial due dates" not in capsys.readouterr().out

    def test_dry_run_writes_nothing_and_says_what_would_change(self, tmp_path, capsys):
        client, code = run_plan(tmp_path, [self.TASK], "--dry-run")
        assert code == 0
        client.update_task.assert_not_called()
        assert list(tmp_path.glob("plan-*.txt")) == []
        out = capsys.readouterr().out
        assert "Call Pat -> Aug 4" in out
        assert out.endswith("Label changes that would be made:\n  Remove 'setdate': Call Pat\n")

    def test_dry_run_names_both_label_changes(self, tmp_path, capsys):
        run_plan(tmp_path, [self.TASK], "--dry-run", busy=_fully_booked())
        assert capsys.readouterr().out.endswith("  Remove 'setdate': Call Pat\n  Add 'atrisk': Call Pat\n")

    def test_quitting_writes_nothing(self, tmp_path):
        client, code = run_plan(tmp_path, [self.TASK], choices=("q",))
        assert code == 1
        client.update_task.assert_not_called()

    @pytest.mark.parametrize("booked", [False, True])  # True: no slot, so parking must leave it alone too
    def test_dash_in_the_editor_writes_nothing(self, tmp_path, capsys, booked):
        client, code = run_plan(
            tmp_path, [self.TASK], choices=("e", "y"), edit=redate("-"), busy=_fully_booked() if booked else ()
        )
        assert code == 0
        client.update_task.assert_not_called()
        (log,) = tmp_path.glob("plan-*.txt")
        assert "s1" not in log.read_text()
        assert capsys.readouterr().out.count("Initial due dates") == 1  # before the edit only

    def test_dash_still_parks_other_tasks(self, tmp_path):
        other = make_task(id="o", due_date="2026-07-20")
        client, _ = run_plan(
            tmp_path, [self.TASK, other], choices=("e", "y"), edit=redate("-"), busy=_fully_booked())
        assert client.update_task.call_args_list[0] == call("o", due_date="2026-08-05")
        assert not [c for c in client.update_task.call_args_list if c.args[0] == "s1"]

    @pytest.mark.parametrize("booked, labels", [(False, ["x"]), (True, ["x", "atrisk"])])
    def test_edited_date_is_written_and_the_label_removed(self, tmp_path, booked, labels):
        client, _ = run_plan(
            tmp_path, [self.TASK], choices=("e", "y"), edit=redate("2026-07-30"),
            busy=_fully_booked() if booked else (),
        )
        client.update_task.assert_called_once_with("s1", due_date="2026-07-30", labels=labels)

    def test_saving_the_editor_unchanged_keeps_a_parked_date(self, tmp_path):
        client, _ = run_plan(
            tmp_path, [self.TASK], choices=("e", "y"), edit=lambda text: text, busy=_fully_booked())
        client.update_task.assert_called_once_with("s1", due_date="2026-08-05", labels=["x", "atrisk"])

    def test_editor_text_shows_no_invented_due_date(self, tmp_path):
        seen = []
        run_plan(tmp_path, [self.TASK, make_task(id="o", due_date="2026-08-04")], choices=("e", "y"),
                 edit=lambda text: seen.append(text) or text, busy=_fully_booked())
        assert "s1\t2026-08-05\tP4\t30m\tCall Pat (no date)" in seen[0].splitlines()
        assert "o\t-\tP4\t30m\tDo the thing (due 2026-08-04)" in seen[0].splitlines()

    def test_failed_write_exits_nonzero(self, tmp_path):
        with patch("todoist_cli.cli._write_plan_date", side_effect=TodoistAPIError("boom")):
            client, code = run_plan(tmp_path, [self.TASK], busy=_fully_booked())
        assert code == 1
        client.update_task.assert_not_called()

    def test_bold_ignores_a_provisional_date_of_today(self):
        it = planner.Item("s1", "Call Pat", 4, TODAY, None, 30, False, setdate=True)
        assert "\x1b[1m" not in cli._format_task_row(it, {}, TODAY, color=True)


class TestTodone:
    """The sample week starts Mon Nov 16 2026, so its window ends Mon Nov 23."""

    def _app(self, *tasks):
        app = make_app()
        client = app.services.client
        client.tasks.clear()
        client.tasks.update({t["id"]: t for t in tasks})
        app.refresh()
        return app

    def test_propose_writes_nothing(self):
        app = self._app(setdate_task(project_id="work"), setdate_task("in", project_id="inbox"))
        before = app.services.client.get_all_open_tasks()
        snap = app.propose_plan()
        assert app.services.client.get_all_open_tasks() == before
        end = date(2026, 11, 23)
        assert app.draft.final_dates == {"s1": end, "in": end}
        assert app.draft.original_dates == {"s1": None, "in": None}
        shown = _find(snap, "in")
        assert (shown["due_date"], shown["original_due_date"], shown["moved"]) == ("2026-11-23", None, True)

    def test_confirm_writes_the_date_and_removes_the_label(self):
        app = self._app(setdate_task(project_id="work", labels=["x", "SetDate"], priority=3))
        app.propose_plan()
        snap = app.confirm_plan()
        task = app.services.client.tasks["s1"]
        assert (task["due"]["date"], task["labels"], task["priority"]) == ("2026-11-23", ["x"], 3)
        assert snap["result"] == {"updated": 1, "skipped": 0, "labels_changed": 1, "failed": 0}
        final, by_id, changes, _labels = app.log.call_args.args
        assert final == {"s1": date(2026, 11, 23)} and by_id["s1"].todoist_due is None
        assert [(i.id, new) for i, new, _ in changes] == [("s1", ["x"])]

    def test_confirm_writes_a_dragged_date(self):
        app = self._app(setdate_task(project_id="inbox"))
        app.propose_plan()
        app.move("s1", "2026-11-19")
        app.confirm_plan()
        task = app.services.client.tasks["s1"]
        assert (task["due"]["date"], task["labels"]) == ("2026-11-19", [])

    def test_task_labelled_after_the_proposal_waits_for_the_next_plan(self):
        app = self._app()
        app.propose_plan()
        late = setdate_task(project_id="work")
        app.services.client.tasks["s1"] = late
        app.confirm_plan()
        assert late["labels"] == ["setdate"] and not late.get("due")

    def test_snapshot_and_move_ignore_the_rule(self):
        app = self._app(setdate_task(project_id="work"), setdate_task("in", project_id="inbox"))
        snap = app.snapshot()
        assert _find(snap, "in")["due_date"] is None
        assert [i.id for i in app._items()] == ["in"]
        app.move("in", "2026-11-18")
        assert app.services.client.tasks["in"]["labels"] == ["setdate"]
