import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from flask import Flask, render_template, jsonify, request
import requests

IST = timezone(timedelta(hours=5, minutes=30))

CLICKUP_API = "https://api.clickup.com/api/v2"
TOKEN = os.environ.get("CLICKUP_TOKEN")
TEAM_ID = os.environ.get("CLICKUP_TEAM_ID", "90161467691")

app = Flask(__name__)
_CACHE = {"tree": None, "fetched_at": None}


def headers():
    if not TOKEN:
        raise RuntimeError("CLICKUP_TOKEN env var is not set")
    return {"Authorization": TOKEN}


def get(path, params=None):
    r = requests.get(f"{CLICKUP_API}{path}", headers=headers(), params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def fmt_date(ms, fmt="%Y-%m-%d"):
    if not ms:
        return None
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=IST).strftime(fmt)
    except (ValueError, TypeError):
        return None


def fmt_datetime(ms):
    return fmt_date(ms, "%Y-%m-%d %H:%M IST")


def extract_checklists(t):
    items = []
    for cl in t.get("checklists", []) or []:
        for it in cl.get("items", []) or []:
            items.append({
                "checklist": cl.get("name"),
                "name": it.get("name"),
                "resolved": it.get("resolved", False),
                "assignee": (it.get("assignee") or {}).get("username") if it.get("assignee") else None,
            })
    return items


def fetch_comments(task_id):
    try:
        data = get(f"/task/{task_id}/comment")
        out = []
        for c in data.get("comments", []) or []:
            user = c.get("user") or {}
            out.append({
                "text": c.get("comment_text") or "".join(part.get("text", "") for part in c.get("comment", []) if isinstance(part, dict)),
                "user": user.get("username") or user.get("email"),
                "date": fmt_datetime(c.get("date")),
                "resolved": c.get("resolved", False),
            })
        return out
    except requests.HTTPError:
        return []


def days_overdue(due_ms):
    if not due_ms:
        return None
    try:
        due = datetime.fromtimestamp(int(due_ms) / 1000, tz=IST).date()
        today = datetime.now(tz=IST).date()
        delta = (today - due).days
        return delta if delta > 0 else None
    except (ValueError, TypeError):
        return None


def flatten_task(t, with_comments=False):
    flat = {
        "id": t.get("id"),
        "name": t.get("name"),
        "description": t.get("description") or t.get("text_content") or "",
        "status": (t.get("status") or {}).get("status"),
        "status_color": (t.get("status") or {}).get("color"),
        "assignees": [a.get("username") or a.get("email") for a in t.get("assignees", [])],
        "due_date": fmt_date(t.get("due_date")),
        "days_overdue": days_overdue(t.get("due_date")),
        "start_date": fmt_date(t.get("start_date")),
        "date_created": fmt_datetime(t.get("date_created")),
        "creator": (t.get("creator") or {}).get("username"),
        "url": t.get("url"),
        "parent": t.get("parent"),
        "action_items": extract_checklists(t),
        "comments": [],
        "subtasks": [],
    }
    return flat


def fetch_list_tasks(list_id):
    """Fetch all tasks (incl. subtasks) in a list, paginated."""
    tasks = []
    page = 0
    while True:
        data = get(
            f"/list/{list_id}/task",
            params={
                "archived": "false",
                "include_closed": "true",
                "subtasks": "true",
                "page": page,
            },
        )
        batch = data.get("tasks", [])
        if not batch:
            break
        tasks.extend(batch)
        if len(batch) < 100:
            break
        page += 1
        time.sleep(0.1)
    return tasks


def nest_subtasks(flat_tasks):
    by_id = {t["id"]: t for t in flat_tasks}
    roots = []
    for t in flat_tasks:
        parent = t.get("parent")
        if parent and parent in by_id:
            by_id[parent]["subtasks"].append(t)
        else:
            roots.append(t)
    return roots


def attach_comments(all_flat_tasks):
    """Fetch comments for each task in parallel (rate-limit aware)."""
    def worker(task):
        task["comments"] = fetch_comments(task["id"])
    with ThreadPoolExecutor(max_workers=5) as ex:
        list(ex.map(worker, all_flat_tasks))


def build_tree(with_comments=True):
    spaces = get(f"/team/{TEAM_ID}/space", params={"archived": "false"}).get("spaces", [])
    tree = []
    all_flat = []
    for space in spaces:
        space_node = {"id": space["id"], "name": space["name"], "folders": [], "lists": []}

        folders = get(f"/space/{space['id']}/folder", params={"archived": "false"}).get("folders", [])
        for folder in folders:
            folder_node = {"id": folder["id"], "name": folder["name"], "lists": []}
            for lst in folder.get("lists", []):
                flat = [flatten_task(t) for t in fetch_list_tasks(lst["id"])]
                all_flat.extend(flat)
                folder_node["lists"].append({
                    "id": lst["id"],
                    "name": lst["name"],
                    "tasks": nest_subtasks(flat),
                })
            space_node["folders"].append(folder_node)

        folderless = get(f"/space/{space['id']}/list", params={"archived": "false"}).get("lists", [])
        for lst in folderless:
            flat = [flatten_task(t) for t in fetch_list_tasks(lst["id"])]
            all_flat.extend(flat)
            space_node["lists"].append({
                "id": lst["id"],
                "name": lst["name"],
                "tasks": nest_subtasks(flat),
            })

        tree.append(space_node)

    if with_comments:
        attach_comments(all_flat)
    return tree


SUMMARY_SYSTEM = """You are a project status reporter. You will be given JSON data for a single project (a ClickUp List) including its tasks, assignees, dates, descriptions, and comments.

Output ONLY in the exact Markdown template below. Follow these rules STRICTLY:
- If a field's data is missing or unknown, leave it BLANK. Do NOT guess, infer, or invent any names, dates, statuses, or events.
- Only summarize comments that actually exist. If a task has no comments, omit its Activity block entirely.
- Use only the data provided. Do not add commentary outside the template.
- Dates must be copied verbatim from the data.

TEMPLATE:

## Project: <list name>

### Tasks
| Task | Status | Assignees | Start Date | End Date |
|------|--------|-----------|------------|----------|
| <name> | <status> | <comma-separated assignees> | <start_date> | <due_date> |

### Description
<project / list description if provided, else leave blank>

### Summary of Projects
Include EVERY task — even if it has no comments or no description. Always use this exact structure. If a bullet has no source data, leave the value blank after the colon (do not write "N/A", "none", or invent anything).

The header line MUST include status, assignees, start date, end date. If `days_overdue` is present and greater than 0, append ` | Due date passed by <days_overdue> days` to the header. If it is null, omit that part.

#### <Task name> — Status: <status> | Assignees: <comma-separated> | Start: <start_date> | End: <due_date>[ | Due date passed by <N> days]
- **Description:** <task description verbatim or paraphrased, else blank>
- **What has happened so far:** <factual summary from comments, else blank>
- **Current issues:** <only if explicitly mentioned in comments, else blank>
- **What will be done next:** <only if explicitly mentioned in comments, else blank>
"""

MEMBERS_SYSTEM = """You are summarizing per-user activity from ClickUp data. You will receive a JSON payload with a list of users; for each user you get the projects they have tasks in, and any comments they authored YESTERDAY (already filtered for you).

Output ONLY in this exact Markdown format. STRICT rules:
- Do NOT invent users, projects, or activities.
- If a user has no comments from yesterday, write "_No activity logged yesterday._" under "What they did yesterday".
- Use ONLY the comment texts provided — do not infer beyond them.
- Keep the bullet structure identical for every user.

TEMPLATE:

## Members Tracking
_Yesterday's date: <yesterday_date>_

### <Username>
- **Projects:** <comma-separated project names>
- **What they did yesterday:**
  - <short factual bullet from a comment>
  - <another bullet>
  (or `_No activity logged yesterday._` if none)
"""


def call_openai(user_content, system=None, model="gpt-4o-mini"):
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("OPENAI_API_KEY env var is not set")
    r = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        json={
            "model": model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system or SUMMARY_SYSTEM},
                {"role": "user", "content": user_content},
            ],
        },
        timeout=180,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def summarize_project(list_name, list_description, tasks):
    payload = {
        "list_name": list_name,
        "list_description": list_description or "",
        "tasks": tasks,
    }
    import json as _json
    return call_openai(_json.dumps(payload, ensure_ascii=False))


def get_tree(force=False):
    if force or not _CACHE["tree"]:
        _CACHE["tree"] = build_tree(with_comments=True)
        _CACHE["fetched_at"] = datetime.now().isoformat()
    return _CACHE["tree"]


def iter_projects(tree):
    """Yield (project_id, project_name, tasks) for every list."""
    for space in tree:
        for folder in space.get("folders", []):
            for lst in folder.get("lists", []):
                yield lst["id"], f"{space['name']} / {folder['name']} / {lst['name']}", lst.get("tasks", [])
        for lst in space.get("lists", []):
            yield lst["id"], f"{space['name']} / {lst['name']}", lst.get("tasks", [])


def walk_tasks(tasks):
    """Yield all tasks (incl. nested subtasks)."""
    for t in tasks:
        yield t
        yield from walk_tasks(t.get("subtasks", []))


@app.route("/")
def index():
    return render_template("index.html", team_id=TEAM_ID)


@app.route("/api/projects")
def api_projects():
    try:
        tree = get_tree()
        projects = [{"id": pid, "name": pname, "task_count": sum(1 for _ in walk_tasks(tasks))}
                    for pid, pname, tasks in iter_projects(tree)]
        return jsonify({"ok": True, "projects": projects})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/summary")
def api_summary():
    selected = set(filter(None, (request.args.get("projects", "") or "").split(",")))
    try:
        tree = get_tree(force=request.args.get("refresh") == "1")
        sections = []
        for pid, pname, tasks in iter_projects(tree):
            if selected and pid not in selected:
                continue
            if not tasks:
                continue
            sections.append(summarize_project(pname, "", tasks))
        full = "\n\n---\n\n".join(sections) if sections else "_No projects selected or no tasks found._"
        return jsonify({"ok": True, "markdown": full, "fetched_at": _CACHE["fetched_at"]})
    except requests.HTTPError as e:
        return jsonify({"ok": False, "error": f"API error: {e.response.status_code} {e.response.text[:300]}"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/members")
def api_members():
    try:
        tree = get_tree(force=request.args.get("refresh") == "1")
        yesterday = (datetime.now(tz=IST).date() - timedelta(days=1))
        y_str = yesterday.strftime("%Y-%m-%d")

        users = {}  # username -> {"projects": set, "yesterday_comments": [text]}
        for pid, pname, tasks in iter_projects(tree):
            for t in walk_tasks(tasks):
                for a in t.get("assignees", []):
                    u = users.setdefault(a, {"projects": set(), "yesterday_comments": []})
                    u["projects"].add(pname)
                for c in t.get("comments", []):
                    user = c.get("user")
                    if not user or not c.get("date"):
                        continue
                    if c["date"].startswith(y_str):
                        u = users.setdefault(user, {"projects": set(), "yesterday_comments": []})
                        u["projects"].add(pname)
                        u["yesterday_comments"].append({"task": t["name"], "text": c["text"]})

        payload = {
            "yesterday_date": y_str,
            "users": [
                {"username": name, "projects": sorted(d["projects"]), "yesterday_comments": d["yesterday_comments"]}
                for name, d in sorted(users.items())
            ],
        }
        import json as _json
        md = call_openai(_json.dumps(payload, ensure_ascii=False), system=MEMBERS_SYSTEM)
        return jsonify({"ok": True, "markdown": md, "fetched_at": _CACHE["fetched_at"]})
    except requests.HTTPError as e:
        return jsonify({"ok": False, "error": f"API error: {e.response.status_code} {e.response.text[:300]}"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/tree")
def api_tree():
    with_comments = request.args.get("comments", "1") != "0"
    try:
        _CACHE["tree"] = build_tree(with_comments=with_comments)
        _CACHE["fetched_at"] = datetime.now().isoformat()
        return jsonify({"ok": True, "tree": _CACHE["tree"], "fetched_at": _CACHE["fetched_at"]})
    except requests.HTTPError as e:
        return jsonify({"ok": False, "error": f"ClickUp API error: {e.response.status_code} {e.response.text}"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5050, debug=True)
