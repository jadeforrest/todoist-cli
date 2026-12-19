"""Tasks the plan moves out of view: planner.moved_out_of_view, the CLI section, Todone's snapshot."""

from datetime import date

from todoist_cli import cli, planner

from .test_planner import item
from .test_todone_core import MONDAY, make_app

D = date  # short alias for the dates below
TUE, WED, THU, FRI = D(2026, 7, 28), D(2026, 7, 29), D(2026, 7, 30), D(2026, 7, 31)
MON, TUE2 = D(2026, 8, 3), D(2026, 8, 4)


def moved_for(items, capacity):
    result = planner.pack(items, capacity)
    return planner.moved_out_of_view(items, result, sorted(capacity)), result


class TestMovedOutOfView:
    def test_task_that_fits_is_not_moved(self):
        capacity = {TUE: 60, WED: 60, THU: 60, FRI: 60}
        moved, _ = moved_for([item("a", minutes=30, deadline=FRI)], capacity)
        assert moved == []

    def test_one_day_past_deadline(self):
        # No time anywhere before the deadline; Monday is the first free day,
        # three days after Friday... so use a deadline on Friday with Monday free.
        capacity = {TUE: 0, WED: 0, THU: 0, FRI: 0, MON: 60}
        moved, _ = moved_for([item("a", minutes=30, deadline=FRI)], capacity)
        assert len(moved) == 1
        m = moved[0]
        assert (m.id, m.original, m.original_kind) == ("a", FRI, "deadline")
        assert m.new_date == MON
        assert m.days_late == 3
        assert m.reason == "no free time before Aug 3"

    def test_exactly_one_day_late(self):
        capacity = {TUE: 0, WED: 0, THU: 60}
        moved, _ = moved_for([item("a", minutes=30, due_date=WED)], capacity)
        assert [(m.original, m.new_date, m.days_late, m.original_kind) for m in moved] == [
            (WED, THU, 1, "due")
        ]

    def test_pushed_past_a_multi_week_blocked_range(self):
        blocked = {D(2026, 7, 28 + n): 0 for n in range(0, 3)}  # Tue-Thu
        blocked.update({D(2026, 8, d): 0 for d in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14)})
        back = D(2026, 8, 17)
        capacity = {**blocked, back: 120}
        moved, _ = moved_for([item("a", minutes=60, deadline=D(2026, 8, 4))], capacity)
        assert [(m.new_date, m.days_late) for m in moved] == [(back, 13)]

    def test_no_slot_has_no_new_date(self):
        capacity = {TUE: 0, WED: 0}
        moved, result = moved_for([item("a", minutes=30, due_date=TUE)], capacity)
        assert result.schedule[TUE] == [] and result.schedule[WED] == []
        assert len(moved) == 1
        assert moved[0].new_date is None
        assert moved[0].days_late is None
        assert moved[0].original == TUE
        assert moved[0].reason == "no free time through Jul 29"

    def test_undated_task_is_not_late(self):
        capacity = {TUE: 0, WED: 60}
        moved, _ = moved_for([item("a", minutes=30), item("b", minutes=90)], capacity)
        assert moved == []

    def test_dated_beyond_horizon_without_slot_is_not_moved(self):
        capacity = {TUE: 0, WED: 0}
        moved, _ = moved_for([item("a", minutes=30, due_date=D(2026, 9, 1))], capacity)
        assert moved == []

    def test_pinned_task_is_never_reported(self):
        capacity = {TUE: 0, WED: 0}
        moved, _ = moved_for([item("a", due_date=TUE, pinned=True)], capacity)
        assert moved == []

    def test_deadline_wins_over_due_date_as_the_original(self):
        capacity = {TUE: 0, WED: 0, THU: 0, FRI: 60}
        moved, _ = moved_for([item("a", minutes=30, due_date=TUE, deadline=WED)], capacity)
        assert [(m.original, m.original_kind, m.days_late) for m in moved] == [(WED, "deadline", 2)]

    def test_finishing_late_counts_from_the_last_chunk(self):
        capacity = {TUE: 30, WED: 0, THU: 30}
        moved, _ = moved_for([item("a", minutes=60, deadline=WED)], capacity)
        assert [(m.new_date, m.days_late) for m in moved] == [(TUE, 1)]

    def test_no_horizon(self):
        result = planner.pack([item("a", due_date=TUE)], {})
        assert planner.moved_out_of_view([item("a", due_date=TUE)], result, []) == []

    def test_order_lists_unplaced_first_then_by_original_date(self):
        capacity = {TUE: 0, WED: 0, THU: 30}
        # One slot for two tasks: the earlier-dated one takes it (late by 2 days),
        # the other gets nothing and is listed first.
        items = [
            item("unplaced", minutes=30, due_date=WED),
            item("placed", minutes=30, due_date=TUE),
        ]
        moved, _ = moved_for(items, capacity)
        assert [(m.id, m.days_late) for m in moved] == [("unplaced", None), ("placed", 2)]

    def test_as_dict_is_json_ready(self):
        m = planner.MovedTask("1", "T", FRI, "deadline", MON, 3, "why")
        assert m.as_dict() == {
            "id": "1", "title": "T", "original": "2026-07-31", "original_kind": "deadline",
            "new_date": "2026-08-03", "days_late": 3, "reason": "why",
        }
        none = planner.MovedTask("1", "T", FRI, "due", None, None, "why").as_dict()
        assert none["new_date"] is None and none["days_late"] is None


class TestPlanOutput:
    def _print(self, items, capacity, capsys, moved):
        result = planner.pack(items, capacity)
        buckets = sorted(capacity)
        earliest = planner.earliest_scheduled_dates(result, buckets)
        cli._print_schedule(result, buckets, earliest, dict(earliest), TUE, moved=moved)
        return capsys.readouterr().out

    def test_section_absent_when_nothing_moved(self, capsys):
        capacity = {TUE: 60, WED: 60}
        out = self._print([item("a", due_date=TUE)], capacity, capsys, [])
        assert "Moved out of view" not in out
        assert out == self._print([item("a", due_date=TUE)], capacity, capsys, None)

    def test_section_is_the_only_addition(self, capsys):
        capacity = {TUE: 0, WED: 0, THU: 60}
        items = [item("a", minutes=30, due_date=WED), item("n", minutes=30, due_date=TUE)]
        # n takes THU, a is late by one day
        result = planner.pack(items, capacity)
        moved = planner.moved_out_of_view(items, result, sorted(capacity))
        assert moved
        without = self._print(items, capacity, capsys, None)
        with_moved = self._print(items, capacity, capsys, moved)
        section = "\nMoved out of view:\n" + "".join(f"   {cli._format_moved(m)}\n" for m in moved)
        assert section in with_moved
        assert with_moved.replace(section, "", 1) == without

    def test_format_lines(self):
        late = planner.MovedTask("1", "Ship it", FRI, "deadline", MON, 3, "no free time before Aug 3")
        assert cli._format_moved(late) == (
            "Ship it (deadline Jul 31) -> Aug 3, 3 days late -- no free time before Aug 3"
        )
        one = planner.MovedTask("1", "Ship it", THU, "due", FRI, 1, "r")
        assert cli._format_moved(one) == "Ship it (due Jul 30) -> Jul 31, 1 day late -- r"
        none = planner.MovedTask("1", "Ship it", THU, "due", None, None, "no free time through Jul 31")
        assert cli._format_moved(none) == "Ship it (due Jul 30) -> no slot -- no free time through Jul 31"


class TestTodoneSnapshot:
    def test_empty_outside_planning(self):
        app = make_app()
        snap = app.refresh()
        assert snap["moved"] == []

    def test_planning_snapshot_carries_the_planners_list(self):
        app = make_app()
        app.refresh()
        snap = app.propose_plan()
        items, capacity = app._items(), app._capacity()
        result = planner.pack(items, capacity)
        expected = [m.as_dict() for m in planner.moved_out_of_view(items, result, sorted(capacity))]
        assert snap["moved"] == expected
        assert app.cancel_plan()["moved"] == []

    def test_forget_drops_the_entry(self):
        draft = __import__("todoist_cli.todone_core", fromlist=["Draft"]).Draft(
            final_dates={}, original_dates={}, at_risk_ids=set(),
            moved=[{"id": "1"}, {"id": "2"}],
        )
        draft.forget("1", MONDAY)
        assert draft.moved == [{"id": "2"}]
