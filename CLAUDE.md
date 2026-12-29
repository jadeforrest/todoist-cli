# CLAUDE.md — todoist-cli

Setup, commands and layout are in README.md. Use the local `.venv/`.

## Testing

- `.venv/bin/python -m pytest` — the gate (~10s idle, ~1000 tests incl. hypothesis properties).
  All Todoist and `gog` calls are mocked; `tests/conftest.py` points config/state at a scratch
  dir and refuses any non-loopback socket connection, so a missed mock fails instead of
  reaching the real API.
- `.venv/bin/python tools/mutate.py` — hand-written targeted mutants (`tools/mutants.toml`),
  seconds; add mutants as you write logic. `tools/swift_mutate.py` does the same for `todone/`.
- `.venv/bin/python tools/crap.py` — CRAP for the Python and Swift functions you touched (~20s; it runs
  both suites). `--base main` for a whole branch. Swift reached only from the Python tests counts.
  Klod's check for this repo is this with `--always-run`, then the next one; the Swift test build
  compiles the Todone app too, so there is no separate `swift build`.
- `.venv/bin/python tools/dupes.py` — clones your change adds, in Python and Swift (seconds; needs Node).
- `.venv/bin/python tools/swift_mutate.py --pytest tests/test_X.py --filter FILE` — plants bugs in moved
  Swift and checks that the Python tests catch them, in throwaway copies. Run it on each piece you move.
- `scripts/mutation.sh` — whole-file mutmut run. Runs nightly on main (`klod nightly`),
  never ahead of a commit.

## Logic moving to Swift

The logic in `todoist_cli/` is moving to `todone/Sources/TodoistEngine` one piece at a time (plan:
`~/Developer/projects/todone-iphone.md`). `todoist_cli/engine.py` is the bridge: it builds and runs
`todoist-engine` and exchanges one JSON line per call.

- To move a function: add a method to `Engine.standard`, make the Python function a wrapper around
  `engine.call`, and delete its Python logic in the same change. Raise a Swift `Refusal` for an answer the
  caller handles, and turn its `kind` back into the Python exception in the wrapper.
- The function's existing Python tests must pass **unedited**. Don't port them in the same change.
- No build step to remember: the first call after the Swift source changes rebuilds it (seconds), and
  builds are kept in `todone/.engine/` (gitignored). `TODOIST_ENGINE` runs a particular build instead.

- `tools/mutants.toml` can target the Swift files too; `tools/mutate.py` rebuilds the engine for those.
  mutmut can't, so its nightly score for a moved file covers only the Python wrapper; use
  `tools/swift_mutate.py --pytest` for the Swift.
- Moved so far: `due_edit` and `planner.recurrence_writable` (2026-12-28). The baseline below predates that.

## Todone app rebuild

When you finish work that changes `todone/Sources/**` or `todone/build-app.sh`, rebuild the app
by running `todone/build-app.sh` from the main checkout. Python-only
changes need no rebuild: the app runs the checkout's Python live.

**Never rebuild from a worktree** (for example `~/.klod/wt/N`). The build records the checkout
path in the bundle's Info.plist (`TodoneRepoPath`), so the app would point at the worktree. A
worker in a worktree does not rebuild; it says in its final message that a Todone rebuild is
needed after the merge.

## Mutation testing (mutmut)

Config is `[tool.mutmut]` in pyproject.toml; it carries the mutate list and the reasons for
each exclusion. `scripts/mutation.sh` is incremental (mutmut re-tests only changed functions);
`scripts/mutation.sh --cold` wipes `reports/mutants/` first — do that before quoting a score.
Output, all gitignored: `reports/mutants/` (working copy and cache), `reports/mutation-results.txt`
(survivors), `reports/mutation-stats.json`. `mutmut show <name>` prints a mutant's diff.

**Sandbox.** paths.py is itself mutated, so a mutant can break the code that keeps tests out
of real config. The script therefore runs mutmut with a scratch `HOME`/`XDG_*`/
`TODOIST_CLI_CONFIG_DIR`, no `TODOIST_API_TOKEN` or `GOG_ACCOUNT`, and a `gog`/`gog-reauth`
on PATH that always exit 97; the conftest socket guard covers HTTP.

**Hypothesis.** mutmut runs each test more than once per process, which trips hypothesis's
`differing_executors` health check. The script sets `HYPOTHESIS_PROFILE=mutation`
(registered in conftest): that check suppressed, `derandomize=True` so a verdict doesn't
depend on the examples drawn, no example database.

**Timeout** is 30x measured test time + 5s (mutmut default 15x + 1s). A timeout counts as a
kill, so keep it generous. `tests/test_swift_mutate.py` is excluded from mutation runs (it
tests a tool in `tools/`, which isn't copied into the sandbox).

**Swift** (`todone/`) is not in the mutmut run: there is no standard Swift mutation tool. The
project's own `tools/swift_mutate.py` is the substitute and is run separately.

### Baseline — cold, 2026-12-05, mutmut 3.10.0

Mutate list: `todoist_cli/planner.py`, `todoist_cli/tracker.py`, `todoist_cli/todone_core.py`,
`todoist_cli/paths.py`, `todoist_cli/due_edit.py`. 3,928 mutants, ~20 min cold. Survivor names:
`tools/mutation-baseline.txt`. `overflow.py` joined the list on 2026-12-24 and `schedule.py` on
2026-12-26; neither has a baseline yet. Compare per-file scores and survivor lists, never the composite
across a changed list. mutmut numbers mutants by position within a function, so editing a
function renumbers its survivors: compare their diffs (`mutmut show`), not just names.

| File | Mutants | Killed | Timeout | Survived | Score |
|---|---:|---:|---:|---:|---:|
| planner.py | 1,182 | 1,091 | 0 | 91 | 92.30% |
| todone_core.py | 1,499 | 1,267 | 0 | 232 | 84.52% |
| tracker.py | 1,037 | 773 | 6 | 258 | 75.12% |
| paths.py | 33 | 33 | 0 | 0 | 100.00% |
| due_edit.py | 177 | 177 | 0 | 0 | 100.00% |
| (composite) | 3,928 | 3,341 | 6 | 581 | 85.21% |

Reading the survivors (not yet fixed):
- **tracker.py** — 170 of its 258 are in terminal/subprocess functions (`_select_arrows` 59,
  `select_event_color` 36, `fetch_busy` 24, `gog_auth_ok` 12, `open_in_editor` 11,
  `run_timer` 10, `run_reauth*` 11, `create_calendar_event` 7). mutmut can't exclude functions, so
  these are mutated but grade mock fidelity, not logic. `gog_error_help` (27) is mostly the
  help text's wording.
- **todone_core.py** — `_detail_view` (68), `_comment_view` (31) and `_task_view` (25) are the
  JSON contract with the Swift app; key names and fallbacks survive because no test pins the
  full shape. Real gap.
- **planner.py** — `render_editor_text` (30) and `_render_at_risk` (10) are mostly header/
  comment wording. The logic survivors worth reading first: `free_minutes` boundaries (`>`/
  `>=` on window edges and busy overlap, `//` vs `/` minute rounding), `pack` (`continue`→
  `break`; the spill-mode strings, since anything but "earlier" behaves as "later"),
  `parse_editor_text` (`continue`→`break`, tab split), `parse_capacity_edits` (`split("=", 1)`),
  `format_minutes(0)`.
- **todone_core.spread** — `minutes <= 0` boundary, `capacity.get(day, 0)` default, `need == 0`.
