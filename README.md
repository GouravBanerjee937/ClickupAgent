# ClickUp Agent

Local Flask app that pulls projects, tasks, subtasks, action items (checklists), and comments from ClickUp, then renders them in a browser. Optional ChatGPT-powered summary report and per-member daily tracking.

## Setup

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
```

## Run

Set environment variables (never commit these):

```bash
export CLICKUP_TOKEN=pk_your_clickup_personal_token
export CLICKUP_TEAM_ID=90161467691           # optional, has a default
export OPENAI_API_KEY=sk-your_openai_key     # optional, only needed for Summary / Members tabs
./.venv/bin/python app.py
```

Open http://127.0.0.1:5050

## Features

- **Workspace Tree** — Spaces → Folders → Lists → Tasks → Subtasks with status, assignees, due dates, description, checklists, and comments.
- **Summary of Projects** — Multi-select project filter; LLM generates a strict-template report per project (tasks table, description, per-task "What happened / Current issues / What's next"). Overdue tasks show "Due date passed by N days". Markdown download.
- **Members Tracking** — Per user: projects they own tasks in + a summary of what they did yesterday (based on comments authored yesterday, IST). Markdown download.

All dates are in IST.

## Notes

- ClickUp's v2 API does not expose the full activity log; only comments are available, so "yesterday's activity" is comment-based.
- The tree is cached in memory after the first fetch — click **Fetch from ClickUp** to refresh.
