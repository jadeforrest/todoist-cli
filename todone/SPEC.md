# Todone

A Mac app for working Todoist's today view and the weekly planner, built on the
same logic as the `todoist` CLI.

## Architecture

- **SwiftUI app** (`todone/`, a SwiftPM package, bundled by `build-app.sh` into an
  ad-hoc-signed `Todone.app`; no developer account needed for local use).
- **Python helper** (`todoist_cli/todone_server.py`) started by the app as
  `.venv/bin/python -m todoist_cli.todone_server`, using the venv of the repo
  checkout the app was built from. One JSON request per line on stdin, one
  response per line on stdout. All the logic lives in `todone_core.py`, which
  reuses `planner.py` (sizing, capacity, packing, at-risk, recurrence rules),
  `client.py` and `tracker.py` (calendar busy times and event writes).
  The CLI and the app compute everything the same way because they call the
  same functions.
- `--fake FIXTURE.json` runs the helper against an in-memory Todoist and
  calendar, so the app can be developed and demoed with no production writes.

## Today view (default)

- Tasks with a due date of today or earlier, in **Overdue** (hidden when empty)
  and **Today**, sorted by due date, then priority (P1 first), then title.
- Header: time left today (`planner.compute_capacity` for today, or 0 on a day
  that isn't a planned day; a weekend day has its @personal allowance) and time scheduled (sum of planner sizes of the
  overdue and today tasks).
- Calendar busy times are cached 15 minutes; capacity is recomputed against the
  current time on every refresh. Tasks reload after every mutation, every 15
  minutes, and on the refresh button (which also refetches the calendar).
- Each row: title, priority (colored flag + leading bar), deadline, labels, and
  icons for overdue, at risk (the planner's own `PlanResult.at_risk` over the
  horizon), pinned (time of day or `@fixed`), and "can't be moved" (a recurring
  rule that would drift — `planner.recurrence_writable`).
- Complete sits alone at the card's left edge, away from the other row buttons: start/stop timer, toggle `@fixed`, details, and a link that opens the task in Todoist.
- Badges on a folded card: open subtasks (count of all levels), comments, and a description.

## Unfolding and editing in place

- Clicking the arrow at a card's right edge, or any part of its header outside
  the title and buttons (or Return on the selected card), unfolds it: the
  description (inline Markdown), every open subtask nested all the way down
  (each can be completed, retitled, or opened in Todoist), and its comments
  (fetched on unfold), with a field to add one (Esc leaves the field, so the
  board's keys work again). Click again or Return to fold.
  The arrow is a larger zone that highlights on hover and shows a pointing hand.
- The title looks like a text box (light fill, thin border), folded or
  unfolded, and clicking it edits it without folding or unfolding the card
  (routing is `HeaderTap` in TodoneCore). Todoist's quick-add syntax
  is read as you type and shown as chips: `p1`–`p4` priority, `@label` (added
  to the task's labels), `#Project` (longest project name; spaces optional),
  `{deadline}` (a date, `{}` clears it), and a due phrase (`tomorrow 3pm`,
  `next fri`, `nov 20`, `in 3 days`, `every mon`). The due phrase goes to
  Todoist as `due_string`, so Todoist decides what it means; click its chip to
  keep it as title text. Tokens already in the old title stay text, so editing
  "Call Tom" doesn't make "Tom" a date. Return saves, Esc cancels.
- Written with the helper's `quick_update`, which returns a snapshot.

## Optimistic changes

- Completing, priority, title edits and `@fixed` show on the card at once:
  the check fills and bounces, the card fades and slides out, and a spinner
  marks anything still on its way to Todoist. If the call fails, the card goes
  back to how Todoist has it and the error shows in the banner.
- While planning, dragging an unpinned task to another day moves its card at
  once (it only edits the proposal) and the helper's snapshot replaces it; a
  failure puts it back. Pinned and `@fixed` drags write to Todoist, so they wait.

## Keyboard

- `j`/`k` (or ↓/↑) select cards in reading order (Inbox, overdue, today, each
  day, the tray), scrolling them into view; Return folds/unfolds; `e` edits the
  title; `1`–`4` set the priority; Esc folds, then clears the selection. Keys
  pass through while typing, in sheets and popovers, and with ⌘/⌃/⌥, except
  ⌥↑/⌥↓, which move the selected card up or down within its own list (nothing
  happens at either end; the card stays selected and in view).
- `?` opens an overview of every shortcut, grouped; any key (or a click) closes
  it and nothing else acts meanwhile. The list is `Shortcuts.all`
  (`TodoneCore/Shortcuts.swift`), the one table the overlay shows and tests
  check against `KeyCommand.from`; add a binding there too. `?` typed into a
  text field is just a character. The window's bottom edge shows a `? help` hint.

## Reordering cards

- ⌥↑/⌥↓ on the selected card, or drag a card onto another card in the same
  list (a line shows where it will land, just before the card dropped on).
- The order is per list (Overdue, Today, each day, the Inbox, Unplanned), held
  in memory and laid over the list when it is shown, so refreshes and actions
  keep it. **It is not saved: relaunching the app resets it.** Nothing is
  written to Todoist.
- A card dragged to a different day still moves to that day; it then takes the
  default place in the new list. New tasks go to the end of a reordered list.

## Adding tasks

- **Add** (header, or ⌘N) opens a popover with the cursor in a quick-add field:
  the same syntax and chips as editing a title in place. With no `#Project` the
  task goes to the Inbox; with no date phrase it has no date, as in Todoist.
  Written with the helper's `add_task`.

## Timers

- **Log** (header, or ⌘L) times work with no task, like `todoist log`: the
  popover opens with the cursor in the title, so ⌘L then typing starts one.
  Type what it is (and optional notes for the event), then stop it from its chip.
- Running timers show in a ribbon under the header, one chip each counting up
  every second, wrapping onto more lines when several run.
- Several can run at once. Stop asks for a Google Calendar event color, then
  writes the event like `todoist start` does. Completing a running task stops it
  first. Each running timer shows in the header with a stop button; right-click
  to discard without logging. Timers live in the helper's memory; quitting mid-timer loses them.

## Scheduling today on the calendar

- **Schedule** (header; off while planning or while a call runs) calls the helper's
  `schedule_today`: today's tasks, as the Today view shows them (overdue
  included), become free events on the primary Google Calendar. Today only, and
  nothing in Todoist changes. The rules are pure functions in
  `todoist_cli/schedule.py`; the `gog` calls are `tracker.GogEvents`.
- It reloads tasks and busy times, runs cleanup, then places:
  - a task due today at a set time, at that time, busy or not, unless its end has passed;
  - every other task, by priority then due date, in the first free block long
    enough between now and the end of today's working hours. Busy time is the
    calendar's plus our own events, which free/busy doesn't report. No splitting.
  - Tasks sized 0 minutes are skipped. A task with an event still to end isn't
    scheduled again; one whose event is over gets a new slot.
  - A day without working hours (weekend, `days_off`) places timed tasks only.
- If busy times or existing events can't be read, nothing is created.
- The snapshot's `schedule` field (only on this answer) has `created`,
  `unplaced` (title and reason) and `error`. The app shows the first two as a
  notice and the error in the red banner.
- Each event has private extended properties: `todone_schedule=1` (the marker),
  `todone_task_id`, `todone_date` (the day) and `todone_due` (the task's due date,
  time included, when scheduled). `schedule.marked_event` re-checks the marker on
  every event a listing returns, and only what it accepts can be deleted.
- **Cleanup** (`cleanup_schedule`, and `todoist schedule-cleanup`) lists marked
  events from the last 30 days through today and deletes one when its end has
  passed, or when `get_task` succeeds and shows the task completed, deleted or
  with a due date other than `todone_due` (a completed recurring task moves to
  its next date). A failed lookup deletes nothing.
- The app calls it after launch, on the 15-minute timer and on the refresh button,
  after the refresh itself. It is not part of the helper's `refresh`, which every
  change goes through. Completing a task deletes its event by task id, in the
  background so completing doesn't wait for the calendar. Calendar errors in
  either are logged by the helper and never fail the action.

## Window size

- When the header's button titles don't fit, Add and Log drop to icons (at the
  default width they do), then Schedule and Planner; tooltips stay.
- The normal window is portrait: 580×800 by default, still resizable (minimum
  460×500). The width scales with the text size (1160 at 2×) and is clamped to
  the screen; the height does not scale. Constants: `WindowLayout.defaultWidth`
  and `defaultHeight`, used for the `WindowGroup`'s `defaultSize`.
- SwiftUI autosaves the frame, so each install is moved to the default size once
  (`WindowLayout.defaultMigrationFrame`, flag `windowSizeMigration` in
  `UserDefaults`, versioned by `WindowLayout.migrationVersion`) on first
  appearance, before the planner saves the normal frame. After that the user's
  own resizing is kept. A text-size change in normal mode still sets the width.

## Planner mode

- When the planner is wider than the window, the whole board (Inbox, Today,
  the day columns and the tray) scrolls sideways.
- The Planner toggle also changes the window frame. Opening the planner saves
  the window's frame and sets it to the visible frame of the screen the window
  is on (menu bar and Dock stay visible; this is not macOS full-screen mode).
  Closing it, by any route (button, ⌘P, menu), restores the saved size and
  position. Refreshing or re-entering while open keeps the first saved frame.
  If that frame is no longer on a connected display, the window is moved onto
  the current screen. Text-size changes leave the filled frame alone while the
  planner is open. Quitting from the planner, or closing the window while it is
  open, restores the frame first, so the next launch doesn't start at the
  filled size. The decisions are
  `PlannerWindow` in TodoneCore; the AppKit calls are
  `AppModel.applyPlannerWindow`.
- Toggle opens one column per planned day after today, out to
  `horizon_days`, plus an **Unplanned** tray (eligible tasks with no date on a
  shown column: undated Inbox work, deadline-only tasks, and weekend dates when
  weekends are off). The today column stays as it is.
- Saturday and Sunday get columns when `weekend_personal_minutes` (plan.toml,
  default 60) is above 0. Their free time is that allowance, not the calendar,
  and their header is marked `@personal`: the plan only puts `@personal` tasks
  there, and other tasks too big for their day spill past the weekend, not onto
  it.
- An **Inbox** panel left of Today lists every open task in the Inbox project
  itself (not in one of its sections), whatever its date. Those tasks aren't
  repeated in the tray; a dated one still shows on its day too.
- Planned time splits a task too big for its day: it fills that day's free
  time and the rest moves to the following days (the card says "through …").
  Pinned tasks stay whole on their day. While planning, a task still on its
  proposed day shows the planner's own split.
- Each column header shows free time and planned time. Clicking it edits that
  day's capacity (`1h30m`, `0`, empty to reset). Overrides last until the app
  quits.
- **Plan** runs `planner.pack` and shows the proposal (the CLI's final dates,
  including parking work dated inside the horizon or earlier that found no
  room: on the last planned day by its deadline if it has one, past the
  horizon if not). The window is tinted and a
  "Planning" banner shows until Confirm or Cancel; moved tasks show old → new.
- While planning, a **Moved out of view** column (after the Unplanned tray)
  lists what the plan can't keep within its own date: tasks scheduled after
  their deadline (or due date if they have no deadline), and tasks with no slot
  in the horizon. Each card shows the title, the original deadline or due date,
  the new date (or "no slot"), days late and a short reason. It is read-only and
  shows an empty state when nothing moves. The list is `moved` in the snapshot
  (`planner.moved_out_of_view`, the same list `todoist plan` prints); it is
  empty outside planning and absent from an older helper's snapshot.
- Confirm writes a plan log (same format as the CLI), applies dates and the
  `atrisk` label changes. Dates are applied only to tasks that are still
  writable when re-fetched at confirm time.
- Green notices ("Plan applied: …", "Added …") fade out after 20 seconds, or
  close with ×. Error and calendar banners stay until dismissed or resolved.

## Moving tasks

- Drag between columns (or onto Today). Outside planning it writes the due date
  immediately; while planning it edits the proposal only.
- `@fixed` tasks can be dragged: the label keeps the planner off a task, not the
  user, and stays on after the move. Since confirming a plan never writes a
  pinned date, a `@fixed` drag writes the due date immediately even while planning.
- Tasks with a time of day can't be dragged (a date-only write would drop the
  time), nor can recurring tasks whose rule would drift; the latter show a lock.
  Movable recurring tasks move one occurrence via the Sync API. A date typed in
  the details form or the title does the same (`due_edit.py`); a new `every …`
  rule replaces the rule.
- Dragging within a column does nothing. The tray is a drag source only.

## Details

- Editable: title, description, priority, due (natural language, e.g. `every
  mon`), deadline (date or none), labels, size, project/section. Size writes the
  native duration if the task has one, otherwise a title hint (`[1h30m]`).
- Comments: list, add, edit. Attachments are listed with links; not editable.
  Each comment has a Copy button and a "Copy comment" context-menu item that put its
  raw Markdown source (line breaks intact) on the clipboard; drag-selection still stops
  at block boundaries.
- Laid out as cards on the window background (Description, Schedule,
  Organize, Comments) under a header band tinted with the priority color,
  with boxed fields, flag buttons for priority and filled/outlined label chips.

## Appearance

- **View → Text Size**: Small, Default, Large, Larger, Largest (⌘+ / ⌘− / ⌘0).
  Scales every font, the column and panel widths, the window widths and the
  details sheet; controls go a size up at Larger and Largest. Remembered between
  launches (`textSize` default; `-textSize largest` on the command line overrides).
- App icon: a white check on a green rounded square, drawn by `make-icon.swift`
  at build time.

## Later

- Attachment upload. Persisting timers across restarts.

## Running it

```bash
todone/build-app.sh                      # builds todone/Todone.app
open -n todone/Todone.app --args --fake --planner   # sample data, planner open, no writes
open todone/Todone.app                   # real data (same config as the CLI: ~/.config/todoist-cli; gog for the calendar)
```

Shortcuts: ⌘N new task, ⌘L log time, j/k select, Return unfold, e edit title, 1–4 priority, Esc back out, ⌘R refresh, ⌘P planner, ⇧⌘P plan, ⌘↩ confirm plan, ⌘+/⌘−/⌘0 text size.
