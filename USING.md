# Using todoist-cli

The shared Todoist API client (`todoist_cli.client.TodoistClient`, REST API v1) and the `todoist`
command. Python code that talks to Todoist imports this client; it doesn't write its own HTTP calls.
Shell scripts and other languages run the `todoist` command.

## Install (Python)

Pin it to a commit of the main checkout. A relative path breaks inside Klod worktrees.

```
todoist-cli @ git+file://localhost/Users/jade/Developer/todoist-cli@<commit>
```

Keep `localhost` in the URL: pip 24 (in rss-to-todoist's and music-utils' venvs) rejects `file:///` with
no host, in requirements files and pyproject alike. Both old and new pip accept this form.

Requires Python 3.11+, `requests` and `python-dotenv`. After merging, install it into the live
checkout's venv before the next scheduled run.

## Token

The token lives in `todoist-cli`'s own config: `~/.config/todoist-cli/.env` (or
`$TODOIST_CLI_CONFIG_DIR/.env`) as `TODOIST_API_TOKEN`. Load it this way, and never read or print
the file's contents:

```python
import os
from dotenv import load_dotenv
from todoist_cli import paths
from todoist_cli.client import TodoistClient, TodoistAPIError

load_dotenv(paths.config_dir() / ".env")
client = TodoistClient(os.environ["TODOIST_API_TOKEN"])
```

## Client methods

Every call raises `TodoistAPIError` on a network or API error. `status` and `body` on it hold the HTTP
status code and response text, or None without a response. `TodoistNetworkError` is the subclass for
"no answer": a POST may still have been applied. Requests have a default timeout and retries.

- Reads: `get_task(id)`, `get_all_open_tasks()`, `get_open_tasks_by_label(label)`,
  `get_open_tasks_by_filter(query)`, `get_project_tasks(project_id)` (every active task in one project,
  subtasks included), `get_projects()`, `get_sections(project_id=None)`, `get_labels()`,
  `get_task_comments(task_id)`, `fetch_attachment_text(url)`.
- Writes: `create_task(content, description=, project_id=, labels=, due_string=, deadline_date=,
  priority=, duration_minutes=)`, `update_task(task_id, ..., clear_deadline=False)`, `move_task(...)`,
  `close_task(id)`, `create_project(name)`, `add_comment(task_id, content)`,
  `update_comment(comment_id, content)`, `delete_comment(comment_id)` (permanent),
  `reschedule_recurring(task_id, due_date, rule)`.

`due` is when Jade plans to do the work; `deadline` is a hard date. Priority 1 is the highest.

## The command

```
todoist create "Title" [-d DESCRIPTION] [-p PROJECT_ID] [-l label1,label2] [--due "tomorrow"]
               [--deadline YYYY-MM-DD] [--priority 1-4] [--duration 30m] [--overflow] [--json]
todoist list | search --label NAME [--json] | filter "today | overdue" | close ID
todoist comment TASK_ID "text" [--json]
todoist comment-delete COMMENT_ID
todoist update ID [...] [--deadline YYYY-MM-DD | --clear-deadline]
todoist schedule-cleanup [--config PATH]
```

- **`create --overflow`**: Todoist allows 300 active tasks per project. When the project (default: the
  Inbox) has 280 or more, subtasks included, the task goes in "<Project> 2" instead, which is created if
  needed. If Todoist rejects the create because the project is full, it retries once there. It exits
  non-zero and creates no task when both are full, when a full `-p` project is itself an overflow
  project, or when the `-p` id is unknown. The overflow project's id is kept in
  `~/.local/state/todoist-cli/overflow.json`, so renaming the project is fine. Two runs at the same
  moment can each create an overflow project, so don't run creates in parallel.
- **`create --json`, `comment --json`**: one JSON object on stdout, `{"id", "project_id", "description"}`;
  nothing on stdout on failure, and warnings go to stderr. For `create` these are the new task's (so
  `project_id` shows an overflow). For `comment`, `id` is the new comment's and the other two are the
  task's; if the task can't be read, no comment is posted.
- **`comment-delete`**: takes the comment's id, not the task's, and can't be undone. After a "not found"
  error, the comment may already be deleted.
- **`update --clear-deadline`**: removes the deadline. It can't be combined with `--deadline`.
- **`schedule-cleanup`**: removes the calendar events Todone's Schedule button made that are over or whose
  task is done. It exits non-zero if the calendar or a task couldn't be read. Todone runs the same cleanup itself.

Installed at `~/.local/bin/todoist` by `ops/install-all.sh`. Don't use the `@crm-todos` label: `crm
todo-sync` owns it. `todoist plan` and Todone never move, date or relabel those tasks (the label is
`$CRM_TODO_LABEL` when set; a launchd- or GUI-launched planner may not inherit your shell's value). See
README "CRM tasks".

## Testing

Never call the real API in tests. Pass a fake `requests.Session` to `TodoistClient(token, session=...)`,
or stub the client.

More: `README.md` and `CLAUDE.md` in this repo.
