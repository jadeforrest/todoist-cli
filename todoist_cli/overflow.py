"""Spill new tasks into "<Project> 2" before a project hits Todoist's 300-task limit.

`todoist create --overflow` counts the target project's active tasks and, from
`FULL_AT` up, creates the task in the target's overflow project instead. The
overflow project's id is recorded in the state directory under the target's id,
so it is still found after a rename, and so the planners can treat undated tasks
in the Inbox's overflow project as Inbox tasks without an extra API call.

There is one level only: an overflow project never gets an overflow of its own.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from todoist_cli import paths
from todoist_cli.client import TodoistAPIError, TodoistClient

# Todoist allows this many active tasks per project, subtasks included.
PROJECT_LIMIT = 300
# Spill from this many: below the limit, to leave room for tasks added elsewhere
# (the app, other tools) between the count and the next run.
FULL_AT = 280


class OverflowProjectError(Exception):
    """No task was created: there is no project to put it in. The message is shown."""


# ---------------------------------------------------------------------------
# The choice
# ---------------------------------------------------------------------------


def has_room(count: int) -> bool:
    return count < FULL_AT


def choose_project(target_id: str, target_count: int, overflow_id: str | None, overflow_count: int) -> str:
    """The id of the project a new task goes in: the target, else its overflow.

    `overflow_id` is None when the target may not have an overflow project.
    Raises OverflowProjectError when neither has room.
    """
    if has_room(target_count):
        return target_id
    if overflow_id is not None and has_room(overflow_count):
        return overflow_id
    raise OverflowProjectError(f"no room in project {target_id} or its overflow project {overflow_id}")


# ---------------------------------------------------------------------------
# The project-full error
# ---------------------------------------------------------------------------

# UNCONFIRMED: nobody has seen v1's real response to a create in a full project.
# The tag and the first wording are what the older Sync API used. The match is
# deliberately narrow, because a false match creates the task a second time or
# hides a real failure; FULL_AT is the main protection and this is a backstop.
# `[^".]*` keeps a match inside one sentence of one JSON string.
_PROJECT_FULL_RE = re.compile(
    r"\bMAX_ITEMS_LIMIT_REACHED\b"
    r'|\bmaximum number of (?:active )?(?:items|tasks) (?:per|in)\b[^".]*\bproject\b'
    r'|\b(?:item|task) limit\b[^".]*\bproject\b'
    r'|\bproject\b[^".]*\b(?:item|task) limit\b',
    re.IGNORECASE,
)


def is_project_full_error(exc: TodoistAPIError) -> bool:
    """True only for a 4xx (never a 429) whose body names the project's task limit."""
    if exc.status is None or not 400 <= exc.status < 500 or exc.status == 429:
        return False
    return _PROJECT_FULL_RE.search(exc.body or "") is not None


# ---------------------------------------------------------------------------
# State: {target project id: overflow project id}
# ---------------------------------------------------------------------------


def state_path() -> Path:
    # Resolved per call, so $XDG_STATE_HOME is honoured whenever it is set.
    return paths.state_dir() / "overflow.json"


def _warn(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def read_state() -> dict[str, str]:
    """The recorded overflow projects; empty, with a warning, if the file is unusable."""
    path = state_path()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not all(isinstance(v, str) for v in state.values()):
            raise ValueError("expected an object of project ids")
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        _warn(f"ignoring the recorded overflow projects in {path}: {exc}")
        return {}
    return state


def write_state(state: dict[str, str]) -> None:
    """Replace the state file in one step, so a reader never sees half of it."""
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="overflow-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def recorded_ids(target_id: str | None) -> frozenset[str]:
    """The target's recorded overflow project id, as a set: empty when there is none."""
    recorded = read_state().get(target_id) if target_id is not None else None
    return frozenset() if recorded is None else frozenset({recorded})


# ---------------------------------------------------------------------------
# Creating a task
# ---------------------------------------------------------------------------


def _find_target(projects: list[dict], project_id: str | None) -> dict:
    """The project a create is aimed at: `project_id`, or the Inbox when None."""
    if project_id is None:
        found = next((p for p in projects if p.get("inbox_project")), None)
        missing = "couldn't find the Inbox among your projects"
    else:
        found = next((p for p in projects if p["id"] == project_id), None)
        missing = f"no project with id {project_id}"
    if found is None:
        raise OverflowProjectError(f"{missing}; no task was created")
    return found


def _find_or_create_overflow(
    client: TodoistClient, target: dict, projects: list[dict], state: dict[str, str]
) -> dict:
    """The target's overflow project: the recorded one, else one named "<Project> 2", else a new one."""
    others = [p for p in projects if p["id"] != target["id"]]
    recorded = next((p for p in others if p["id"] == state.get(target["id"])), None)
    if recorded is not None:
        return recorded
    name = f"{target['name']} 2"
    project = next((p for p in others if p["name"] == name), None) or client.create_project(name)
    try:
        write_state({**state, target["id"]: project["id"]})
    except OSError as exc:
        # The next run finds the project by name, so the task can still go in.
        _warn(f"could not record {name!r} as the overflow project in {state_path()}: {exc}")
    return project


def _is_overflow_project(project_id: str, state: dict[str, str]) -> bool:
    return any(o == project_id and t != project_id for t, o in state.items())


def _choose(
    client: TodoistClient, target: dict, target_count: int, projects: list[dict], state: dict[str, str]
) -> str:
    """`choose_project` for this target, looking up its overflow project only when it is needed."""
    if has_room(target_count):
        return choose_project(target["id"], target_count, None, 0)
    if _is_overflow_project(target["id"], state):
        raise OverflowProjectError(
            f"{target['name']!r} is full ({target_count} active tasks) and is itself an overflow "
            "project, so it gets no overflow of its own; no task was created"
        )
    project = _find_or_create_overflow(client, target, projects, state)
    count = len(client.get_project_tasks(project["id"]))
    try:
        chosen = choose_project(target["id"], target_count, project["id"], count)
    except OverflowProjectError:
        raise OverflowProjectError(
            f"{target['name']!r} and its overflow project {project['name']!r} are both full "
            f"({target_count} and {count} active tasks; the cutoff is {FULL_AT}); no task was created"
        ) from None
    print(f"NOTE: {target['name']!r} is full; using {project['name']!r}.", file=sys.stderr)
    return chosen


def create_task(client: TodoistClient, project_id: str | None, create: Callable[[str], dict]) -> dict:
    """Call `create(project id)` for `project_id` (None: the Inbox) or its overflow project.

    When Todoist says the target is full despite the count, retries once in the
    overflow project. Nothing else is retried: after a network error the task
    may already exist.
    """
    projects = client.get_projects()
    target = _find_target(projects, project_id)
    state = read_state()
    count = len(client.get_project_tasks(target["id"]))
    chosen = _choose(client, target, count, projects, state)
    try:
        return create(chosen)
    except TodoistAPIError as exc:
        may_spill = chosen == target["id"] and not _is_overflow_project(chosen, state)
        if not (may_spill and is_project_full_error(exc)):
            raise
    # Todoist says the target is at its limit, whatever the count said.
    return create(_choose(client, target, PROJECT_LIMIT, projects, state))
