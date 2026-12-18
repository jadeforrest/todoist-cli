"""Tasks owned by `crm todo-sync` (label crm-todos / $CRM_TODO_LABEL) are never
rescheduled or relabelled by any planner."""

import argparse
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest

from todoist_cli import cli, planner, todone_fake
from todoist_cli.todone_core import TodoneError
from tests.test_planner import make_config, make_task
from tests.test_todone_core import MONDAY, _find, make_app

TODAY = date(2026, 12, 17)  # a Thursday


def crm_task(id="c1", labels=("crm-todos",), due_date=None, **kw):
    task = make_task(id=id, due_date=due_date, **kw)
    task["labels"] = list(labels)
    return task


def build(tasks, inbox="inbox"):
    return planner.build_items(tasks, inbox, TODAY, make_config())


class TestIsCrmOwned:
    @pytest.mark.parametrize("env", [{}, {"CRM_TODO_LABEL": ""}])
    def test_default_label_when_unset_or_empty(self, env):
        assert planner.is_crm_owned({"labels": ["crm-todos"]}, env)
        assert not planner.is_crm_owned({"labels": ["other"]}, env)

    def test_set_value_replaces_default(self):
        env = {"CRM_TODO_LABEL": "mine"}
        assert planner.is_crm_owned({"labels": ["mine"]}, env)
        assert not planner.is_crm_owned({"labels": ["crm-todos"]}, env)

    @pytest.mark.parametrize("configured", ["Mine", "@mine", "@MINE", " @Mine "])
    def test_case_and_leading_at_ignored(self, configured):
        assert planner.is_crm_owned({"labels": ["MINE"]}, {"CRM_TODO_LABEL": configured})

    def test_task_label_case_ignored(self):
        assert planner.is_crm_owned({"labels": ["CRM-Todos"]}, {})

    def test_no_labels(self):
        assert not planner.is_crm_owned({}, {})
        assert not planner.is_crm_owned({"labels": None}, {})

    def test_reads_os_environ_by_default(self, monkeypatch):
        monkeypatch.setenv("CRM_TODO_LABEL", "x")
        assert planner.is_crm_owned({"labels": ["x"]})
        assert not planner.is_crm_owned({"labels": ["crm-todos"]})


class TestPinning:
    def test_dated_crm_task_is_pinned(self):
        (it,) = build([crm_task(due_date="2026-12-18")])
        assert it.pinned and it.crm and not it.date_writable and not it.hand_movable

    def test_dateless_crm_task_is_pinned(self):
        t = crm_task()
        t["project_id"] = "inbox"
        (it,) = build([t])
        assert it.pinned and it.crm and it.due_date is None

    def test_other_task_not_pinned(self):
        (it,) = build([crm_task(labels=("x",), due_date="2026-12-18")])
        assert not it.pinned and not it.crm

    def test_env_label_pins(self, monkeypatch):
        monkeypatch.setenv("CRM_TODO_LABEL", "@Owned")
        (it,) = build([crm_task(labels=("owned",), due_date="2026-12-18")])
        assert it.crm
        (it,) = build([crm_task(labels=("crm-todos",), due_date="2026-12-18")])
        assert not it.crm

    def test_hand_built_crm_item_is_not_writable_even_if_unpinned(self):
        it = planner.Item("a", "x", 1, date(2026, 12, 18), None, 30, False, crm=True)
        assert not it.date_writable and not it.hand_movable


def plan(tasks, minutes=120):
    buckets = planner.weekday_buckets(TODAY, 6)
    capacity = {d: minutes for d in buckets}
    items = build(tasks)
    result = planner.pack(items, capacity)
    final = planner.park_unplaced_dates(planner.earliest_scheduled_dates(result, buckets), items, TODAY, buckets)
    return items, result, final, capacity, buckets


class TestPlanner:
    def test_dated_crm_task_is_not_moved(self):
        items, result, final, *_ = plan([crm_task(due_date="2026-12-18"), make_task(id="o", due_date="2026-12-18")])
        crm_item = next(i for i in items if i.id == "c1")
        assert final.get("c1") == date(2026, 12, 18)
        assert crm_item.due_date == date(2026, 12, 18)

    def test_overdue_crm_task_is_not_rolled_forward(self):
        items, result, final, *_ = plan([crm_task(due_date="2026-12-10")])
        assert "c1" not in {i.id for i in result.unplanned}
        # Shown on today for capacity, but the plan never dates it differently from the caller's view:
        # _apply_plan refuses a write for it (see TestApplyPlan).
        (it,) = items
        assert not it.date_writable

    def test_dateless_crm_task_is_never_dated(self):
        t = crm_task()
        t["project_id"] = "inbox"
        items, result, final, *_ = plan([t])
        assert "c1" not in final
        assert [i.id for i in result.unplanned] == ["c1"]
        assert result.unscheduled == [] and result.at_risk == []

    def test_crm_task_uses_capacity_on_its_day(self):
        crm = crm_task(due_date="2026-12-18", duration={"amount": 90, "unit": "minute"})
        buckets = planner.weekday_buckets(TODAY, 6)
        capacity = {d: 120 for d in buckets}
        result = planner.pack(build([crm]), capacity)
        day = date(2026, 12, 18)
        assert [c.item.id for c in result.schedule[day]] == ["c1"]
        # another task due that day only fits in what the CRM task left over
        other = make_task(id="o", due_date="2026-12-18", duration={"amount": 60, "unit": "minute"})
        result = planner.pack(build([crm, other]), capacity)
        assert sum(c.minutes for c in result.schedule[day] if c.item.id == "o") == 30
        assert sum(c.minutes for c in result.schedule[day]) == 120

    def test_park_unplaced_skips_hand_built_crm_item(self):
        it = planner.Item("a", "x", 1, TODAY - timedelta(days=3), None, 30, False, crm=True)
        buckets = planner.weekday_buckets(TODAY, 6)
        assert planner.park_unplaced_dates({}, [it], TODAY, buckets) == {}


class TestLabels:
    def _items(self):
        return build([crm_task(due_date="2026-12-18"), make_task(id="o", due_date="2026-12-18")])

    def test_no_label_add_for_crm_task_but_for_other(self):
        items = self._items()
        changes = cli._pending_label_changes(items, {"c1", "o"}, {"c1": ["crm-todos"], "o": []})
        assert [(i.id, a) for i, _l, a in changes] == [("o", "add")]

    def test_no_label_removal_for_crm_task_but_for_other(self):
        items = self._items()
        at_risk = cli._AT_RISK_LABEL
        changes = cli._pending_label_changes(items, set(), {"c1": ["crm-todos", at_risk], "o": [at_risk]})
        assert [(i.id, a) for i, _l, a in changes] == [("o", "remove")]


class TestApplyPlan:
    def test_no_update_for_crm_task_other_tasks_updated(self):
        items = build([crm_task(due_date="2026-12-18"), make_task(id="o", due_date="2026-12-18")])
        client = MagicMock()
        final = {"c1": date(2026, 12, 23), "o": date(2026, 12, 21)}
        updated, skipped, *_ = cli._apply_plan(client, items, final, [])
        client.update_task.assert_called_once_with("o", due_date="2026-12-21")
        assert (updated, skipped) == (1, 1)

    def test_hand_built_unpinned_crm_item_not_written(self):
        it = planner.Item("a", "x", 1, date(2026, 12, 18), None, 30, False, crm=True)
        client = MagicMock()
        cli._apply_plan(client, [it], {"a": date(2026, 12, 23)}, [(it, ["l"], "add")])
        client.update_task.assert_not_called()

    def test_dateless_crm_task_not_written(self):
        t = crm_task()
        client = MagicMock()
        cli._apply_plan(client, build([t | {"project_id": "inbox"}]), {"c1": date(2026, 12, 23)}, [])
        client.update_task.assert_not_called()

    def test_editor_text_cannot_date_a_crm_task(self, capsys):
        items = build([crm_task(due_date="2026-12-18"), make_task(id="o", due_date="2026-12-18")])
        by_id = {i.id: i for i in items}
        final = {"c1": date(2026, 12, 18)}
        cli._apply_editor_edits("c1\t2026-12-25\nxx\no\t2026-12-22\n", by_id, final)
        assert final == {"c1": date(2026, 12, 18), "o": date(2026, 12, 22)}
        assert "owned by crm todo-sync" in capsys.readouterr().err
        client = MagicMock()
        cli._apply_plan(client, items, final, [])
        client.update_task.assert_called_once_with("o", due_date="2026-12-22")


def _add(app, task):
    app.services.client.tasks[task["id"]] = task


def _crm(id, due_offset, today=MONDAY):
    due = None if due_offset is None else {
        "date": (today + timedelta(days=due_offset)).isoformat(), "string": "x", "is_recurring": False}
    project = "work" if due else "inbox"  # a dateless task is only visible in the Inbox
    return {"id": id, "content": f"CRM {id}", "priority": 1, "project_id": project, "due": due,
            "labels": ["crm-todos"]}


class TestTodone:
    def test_snapshot_shows_dated_crm_task_on_its_day(self):
        app = make_app()
        _add(app, _crm("c1", 2))
        snap = app.refresh()
        col = next(c for c in snap["columns"] if c["date"] == "2026-11-18")
        assert "c1" in [t["id"] for t in col["tasks"]]
        assert _find(snap, "c1")["pinned"] is True and _find(snap, "c1")["movable"] is False

    @pytest.mark.parametrize("offset", [2, None])
    def test_move_refuses_crm_task(self, offset):
        app = make_app()
        _add(app, _crm("c1", offset))
        app.refresh()
        before = dict(app.services.client.tasks["c1"])
        with pytest.raises(TodoneError, match="crm todo-sync"):
            app.move("c1", "2026-11-20")
        assert app.services.client.tasks["c1"] == before

    def test_move_refuses_crm_task_while_planning(self):
        app = make_app()
        _add(app, _crm("c1", 2))
        app.refresh()
        app.propose_plan()
        with pytest.raises(TodoneError, match="crm todo-sync"):
            app.move("c1", "2026-11-20")

    @pytest.mark.parametrize("method", ["quick_update", "update_details"])
    def test_date_edit_refused_with_reason(self, method):
        app = make_app()
        _add(app, _crm("c1", 2))
        app.refresh()
        before = dict(app.services.client.tasks["c1"])
        with pytest.raises(TodoneError, match="crm todo-sync owns"):
            getattr(app, method)("c1", {"due_string": "tomorrow", "content": "new"})
        assert app.services.client.tasks["c1"] == before

    @pytest.mark.parametrize("method", ["quick_update", "update_details"])
    def test_non_date_edit_succeeds(self, method):
        app = make_app()
        _add(app, _crm("c1", 2))
        app.refresh()
        getattr(app, method)("c1", {"content": "renamed", "priority": 2})
        task = app.services.client.tasks["c1"]
        assert task["content"] == "renamed"
        assert task["due"]["date"] == "2026-11-18"

    def test_other_task_date_edit_still_works(self):
        app = make_app()
        app.refresh()
        app.quick_update("t1", {"due_string": "tomorrow"})

    def test_confirm_plan_never_writes_crm_task(self):
        app = make_app()
        _add(app, _crm("c1", -3))
        _add(app, _crm("c2", None))
        app.refresh()
        app.propose_plan()
        app.draft.final_dates["c1"] = MONDAY + timedelta(days=4)
        app.draft.final_dates["c2"] = MONDAY + timedelta(days=4)
        before = {k: dict(app.services.client.tasks[k]) for k in ("c1", "c2")}
        app.confirm_plan()
        assert {k: app.services.client.tasks[k] for k in ("c1", "c2")} == before
