# Moving logic from Python to Swift

The logic in `todoist_cli/` is moving to `todone/Sources/TodoistEngine`, so that an iPhone app can share it with the
Mac app and the `todoist` command. It moves one small piece at a time, behind the same Python functions. This is a
[strangler fig](https://martinfowler.com/bliki/StranglerFigApplication.html): the old code stays in use while the new
code replaces it from the inside.

`todoist_cli/engine.py` is the bridge. It builds and runs `todoist-engine`, and sends it one line of JSON per call.

The worked example is commit `57f96a9`, which moved `due_edit.py`. Read it before your first move.

## Rules

1. **One live copy.** Delete the Python logic in the same change that adds the Swift. Never leave both.
2. **The Python function stays**, with the same name, arguments, return type and exceptions. Callers don't change.
3. **Existing tests pass unedited.** They are what proves the move. If one has to change, stop: either the behaviour
   changed or the piece is the wrong shape to move yet.
4. **No behaviour changes**, not even fixes. If you find a bug, move it as it is and report it.
5. **Pure logic only, for now.** Files, the network, `gog` and the terminal stay in Python.

## Choosing a piece

Start with functions that call no other Python logic. A piece brings along whatever it calls, so look first:
`due_edit` needed `planner.recurrence_writable`, which had to move with it.

Good pieces take and return text, numbers, dates and flags, and have tests that patch nothing. Functions that take or
return the planner's objects follow "Planner objects" below. Anything whose tests replace Python internals (`cli.py`,
`tracker.py`) needs tests that don't first, and is not a Klod job until it has them.

`client.py` has them: `tests/test_client_http.py` checks the HTTP that `TodoistClient` really sends, against a pretend
Todoist on 127.0.0.1. Before moving any of the client, add what is missing there, against the Python. In a test, take the
`todoist` fixture, script the answers, make the call, then look at what arrived:

```python
def test_a_read_is_tried_again(todoist):
    todoist.reply(Reply(503), Reply(200, {"id": "7"}))  # or HANG_UP, STALL, or a function from the request to one
    assert todoist.client.get_task("7") == {"id": "7"}
    assert [request.path for request in todoist.requests] == ["/api/v1/tasks/7"] * 2
```

- A request with no scripted reply fails the test, and so does a reply nobody asked for.
- Only `api.todoist.com` and `files.todoist.com` over https are answered. Name any other with
  `todoist.serve("https://cdn.example")`.
- `todoist.timeouts` and `todoist.retry_afters` hold the waits the client asked for. No test really waits that long.
- Tests use only the constructor, the public methods, the errors raised and these records, never the session inside.

The fixture's `pretend_todoist` is the only part that knows the client uses `requests`. It is what a move to Swift
replaces: the new one has to send the Swift client's requests to the server and fill in the same records. The tests
themselves stay as they are. They pin today's behaviour, bugs included; those are marked "Odd:". The older mocked tests
in `tests/test_client.py` look inside the session, so they can't judge a Swift client: what happens to them, and to rule 5,
has to be decided before the client moves.

## Steps

1. **Run the piece's tests** and note which files they are in. If a branch has no test, add one against the Python first,
   in its own commit.
2. **Write the Swift** in `TodoistEngine`, in a file named for the subject, not the Python module. Reuse `Day`
   (dates) and `Text.swift` (words, numbers, quoting). No UI, no `Process`, no third-party packages. Move the comments that
   say why.
3. **Add a method** to `Engine.standard` in `Methods.swift`, named `subject.verb`. Dates cross as `YYYY-MM-DD`. Return
   `orNull(...)` for an optional string.
4. **For an answer the caller handles as an exception**, throw `Refusal(kind:message:)`. Any other error means a bug, or
   a number that doesn't fit in 64 bits (`BadParam`). Nothing may trap: a crash ends the engine, not just the call.
5. **Turn the Python function into a wrapper** and delete what it no longer uses:

   ```python
   def plan(task: dict, text: str, today: date) -> DueEdit:
       try:
           edit = engine.call("due_edit.plan", {"text": text, "today": today.isoformat(), ...})
       except engine.EngineRefusal as refusal:
           raise DueEditError(str(refusal)) from None
       return DueEdit(...)
   ```

6. **Compare old and new on random input** (below). Fix every difference, or explain it in the commit message.
7. **Test what Python gave for free.** `date`, `re`, `str.split` and integers of any size came with guarantees that
   hand-written Swift doesn't have. Put these tests in a new Python file that compares with Python's own library, as
   `tests/test_due_text_calendar.py` does.
8. **Point `tools/mutants.toml` at the Swift** for any mutant whose Python text is gone. To find them all, count each
   mutant's old text in its file: every count must be 1.
9. **Run the checks:**

   ```bash
   .venv/bin/python tools/dupes.py --base main
   .venv/bin/python tools/crap.py --base main --always-run
   .venv/bin/python tools/swift_mutate.py --pytest tests/test_THIS.py --since main
   ```

   The last one plants bugs in the new Swift. Run `git add -N` on new Swift files first: git's diff leaves out files it
   doesn't track, so `--since main` would plant no bugs in them. Every survivor needs a test, or a comment at the code
   saying why it can't be caught.
10. **Update "Moved so far"** at the end of this page, and say in the final message that Todone needs a rebuild.

There is no build step: the first call after the Swift changes rebuilds the engine, in about 5 seconds.

## Planner objects

`Item`, `PlanConfig`, `PlanResult`, `ScheduledChunk` and `MovedTask` stay Python dataclasses until their last Python user
is gone. How they cross:

- **An `Item` crosses as a JSON object of its fields**, same names, dates as `YYYY-MM-DD` or null. One Python helper
  writes it and one Swift `PlanItem` reads it. Every method that takes items uses those two.
- **Swift refers to an item by its position in the list it was sent**, never by its ID. The wrapper puts the original Python
  object back, so callers keep getting the objects they passed in, and two items with one ID stay two.
- **A dictionary keyed by date crosses as a list of `[date, value]` pairs**, both ways. A Swift dictionary loses the order.
- **Send what the function reads, not the whole object**: a few settings instead of a `PlanConfig`, and only the task fields
  that are used.
- **Cross once per operation.** Pack a week in one call, not one call per item.
- **The environment, the clock and settings files stay in Python.** Pass in today, now, the CRM label and the time zone.

## Where Swift and Python differ

Match Python. The comparison below has to try each one that applies.

| | Python | Swift |
|---|---|---|
| Comparing text | by code point | by canonical equivalence: compare `unicodeScalars` |
| Lowercase, digits, letters, spaces | Unicode 16 | the newer tables of the installed Swift |
| Length and position in text | code points | graphemes: use `unicodeScalars` |
| Sorting | keeps ties in order | not promised: add the position as the last key |
| `//` and `%` on negatives | round down | round toward zero |
| `round()` | halves to even | halves away from zero |
| `sum()` of floats | compensated | plain |
| Integers | any size | 64 bits: check for overflow |
| Two times in the same zone | compared and subtracted by wall clock | by instant, an hour apart across a clock change |
| True or false | `""`, `0`, `[]` and missing are all false | only `false` |

One input can't reach Swift: text with half an emoji (a lone surrogate) raises `EngineError`. Leave it out of the
comparison.

## Comparing old and new

Run this as a throwaway script; don't commit it. Kept outside the checkout, it needs the checkout on `sys.path`. Build the input from words the function knows, since plain random text
rarely gets past the first `if`.

```python
import subprocess, sys, types
from hypothesis import given, settings, strategies as st

def before(module, revision="main"):
    """todoist_cli.<module> as it was at `revision`."""
    source = subprocess.run(["git", "show", f"{revision}:todoist_cli/{module}.py"],
                            capture_output=True, text=True, check=True).stdout
    old = types.ModuleType(f"todoist_cli.{module}_before")
    old.__package__ = "todoist_cli"
    sys.modules[old.__name__] = old
    exec(compile(source, f"{module}_before.py", "exec"), old.__dict__)
    return old

from todoist_cli import planner as new
old = before("planner")
words = st.sampled_from(["every", "every!", "other", "mon", "month", "last", "day", "3", "15th", ",", "  "])
text = st.lists(words, max_size=6).map(" ".join) | st.text(max_size=12)

@settings(max_examples=15000, deadline=None, database=None)
@given(text)
def same(value):
    assert old.recurrence_writable(value) == new.recurrence_writable(value)

same()
```

## The Python tests stay

Once a piece has moved, its Python tests are the tests of the Swift: there are no Swift ones for it. Keep them until its
Python wrapper is deleted, which happens at the end, when the `todoist` command itself is in Swift. Then each test moves to
Swift, or runs against the finished command. A test can go sooner only if removing it leaves every planted bug still caught.

## When to stop and ask

- An existing test needs editing.
- Old and new differ, and it isn't clear which is right.
- The piece pulls in much more than expected, or needs a file, the network or the calendar.
- The bridge itself (`engine.py`, `Engine.swift`) needs to change.

## Moved so far

| Python | Swift | Tests | When |
|---|---|---|---|
| `due_edit` | `DueEdit.swift`, `DueText.swift` | `test_due_edit.py`, `test_due_text_calendar.py` | 2026-12-28 |
| `planner.recurrence_writable` | `Recurrence.swift` | `test_planner.py`, `test_due_text_calendar.py` | 2026-12-28 |
| `planner.title_size_minutes`, `with_size_hint`, `explicit_size` | `TaskSize.swift` | `test_planner.py`, `test_planner_sizes.py` | 2026-12-29 |
| `planner.format_minutes`, `parse_minutes` | `Minutes.swift` | `test_planner.py`, `test_planner_sizes.py` | 2026-12-29 |

Next, in the planner: `parse_capacity_edits`, which reads "07-28=1h30m" and now calls only `parse_minutes`. `parse_size` stays
in Python: it only fills in the default.
