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

Every call raises `TodoistAPIError` on a network or API error. Requests have a default timeout and
retries.

- Reads: `get_task(id)`, `get_all_open_tasks()`, `get_open_tasks_by_label(label)`,
  `get_open_tasks_by_filter(query)`, `get_projects()`, `get_sections(project_id=None)`, `get_labels()`,
  `get_task_comments(task_id)`, `fetch_attachment_text(url)`.
- Writes: `create_task(content, description=, project_id=, labels=, due_string=, deadline_date=,
  priority=, duration_minutes=)`, `update_task(task_id, ...)`, `move_task(...)`, `close_task(id)`,
  `add_comment(task_id, content)`, `update_comment(comment_id, content)`,
  `reschedule_recurring(task_id, due_date, rule)`.

`due` is when Jade plans to do the work; `deadline` is a hard date. Priority 1 is the highest.

## The command

```
todoist create "Title" [-d DESCRIPTION] [-p PROJECT_ID] [-l label1,label2] [--due "tomorrow"]
               [--deadline YYYY-MM-DD] [--priority 1-4] [--duration 30m]
todoist list | search --label NAME [--json] | filter "today | overdue" | comment ID "text" | close ID
todoist update ID [...]
```

Installed at `~/.local/bin/todoist` by `ops/install-all.sh`. Don't use the `@crm-todos` label: `crm
todo-sync` owns it. `todoist plan` and Todone never move, date or relabel those tasks (the label is
`$CRM_TODO_LABEL` when set; a launchd- or GUI-launched planner may not inherit your shell's value). See
README "CRM tasks".

## Testing

Never call the real API in tests. Pass a fake `requests.Session` to `TodoistClient(token, session=...)`,
or stub the client.

More: `README.md` and `CLAUDE.md` in this repo.
