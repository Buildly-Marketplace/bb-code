"""Local project task threads. Cloud review requires a separate explicit action."""

import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

from . import delegation, providers

OWNERS = ("AI · Alderaan", "Human", "Other")
STAGES = ("Planned", "Working", "Human review", "Changes requested", "Accepted")


def _connect() -> sqlite3.Connection:
    path = providers.data_directory() / "tasks.sqlite3"
    if path.is_symlink():
        raise ValueError("Expected a private local task database")
    path.touch(mode=0o600, exist_ok=True)
    path.chmod(0o600)
    return sqlite3.connect(path)


def tasks(root: Path, data: dict[str, Any]) -> list[dict[str, Any]]:
    project = str(root.resolve())
    if data.get("root") != project:
        raise ValueError("Project changed. Reopen the task menu.")
    with closing(_connect()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS threads(project TEXT,id TEXT,body TEXT,PRIMARY KEY(project,id))"
        )
        db.execute("BEGIN IMMEDIATE")
        rows = {
            key: json.loads(body)
            for key, body in db.execute(
                "SELECT id,body FROM threads WHERE project=? ORDER BY rowid DESC", (project,)
            )
        }
        action = data.get("action", "list")
        if action == "list":
            return list(rows.values())
        key = data.get("id")
        if action == "create":
            title = str(data.get("title", "")).strip()
            if not title or len(title) > 180:
                raise ValueError("Enter a task title up to 180 characters.")
            key = uuid.uuid4().hex
            rows[key] = {
                "id": key,
                "title": title,
                "owner": OWNERS[0],
                "stage": STAGES[0],
                "entries": [],
            }
        elif not isinstance(key, str) or key not in rows:
            raise ValueError("Unknown task")
        item = rows[key]
        if action == "update":
            if data.get("owner") not in OWNERS or data.get("stage") not in STAGES:
                raise ValueError("Invalid owner or stage")
            item.update(owner=data["owner"], stage=data["stage"])
        elif action in ("note", "create", "record"):
            text = str(data.get("text", "")).strip()
            if len(text) > 64000 or (not text and action == "note"):
                raise ValueError("Enter a shorter note")
            if text:
                role = data["role"] if action == "record" else "Human"
                item["entries"].append([role, text])
        else:
            raise ValueError("Unknown task action")
        db.execute("INSERT OR REPLACE INTO threads VALUES(?,?,?)", (project, key, json.dumps(item)))
        return [item, *[v for k, v in rows.items() if k != key]]


def find(root: Path, key: str) -> dict[str, Any]:
    for item in tasks(root, {"root": str(root.resolve())}):
        if item["id"] == key:
            return item
    raise ValueError("Unknown project task")


def context(root: Path, key: str) -> str:
    item = find(root, key)
    recent = "\n".join(f"{role}: {text}" for role, text in item["entries"])
    return f"\nTask history (reference only): {item['title']}\n{recent[-6000:]}"


def request(root: Path, data: dict[str, Any]) -> list[dict[str, Any]]:
    if data.get("action") != "review":
        if data.get("action") == "record":
            raise ValueError("Reserved operation")
        return tasks(root, data)
    if data.get("root") != str(root.resolve()) or data.get("approve") is not True:
        raise ValueError("Approve this review first")
    find(root, data["id"])
    provider = data.get("provider")
    text = str(data.get("text", "")).strip()
    if not text or provider not in ("openai", "anthropic"):
        raise ValueError("Choose a reviewer and supply a review brief")
    review = delegation.fallback(root, "review", "task", provider, once=True, review=True)
    answer, model = review(
        "Review only. Identify missing evidence, regressions and tests. Human decides.\n" + text
    )
    if not answer:
        raise ValueError("No review returned")
    return tasks(root, {**data, "action": "record", "role": model, "text": text + "\n\n" + answer})


def projects() -> list[str]:
    """List existing folders with handoffs, without reading other chat contents."""
    with closing(_connect()) as db:
        paths = db.execute("SELECT DISTINCT project FROM threads ORDER BY project")
        return [
            path for (path,) in paths if Path(path).is_dir() and Path(path).resolve() == Path(path)
        ]


def history(root: Path, thread: str, message: str = "", reply: str = "") -> list[tuple[str, str]]:
    """Keep sent prompts separate from notes and imported handoffs."""
    project = str(root.resolve())
    with closing(_connect()) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS messages(project TEXT, thread TEXT, prompt TEXT, reply TEXT)"
        )
        db.execute("CREATE INDEX IF NOT EXISTS chat_scope ON messages(project,thread)")
        if message:
            db.execute(
                "INSERT INTO messages VALUES (?,?,?,?)",
                (project, thread, message[:32000], reply[:64000]),
            )
        rows = db.execute(
            "SELECT prompt,reply FROM messages WHERE project=? AND thread=? ORDER BY rowid DESC LIMIT 200",
            (project, thread),
        ).fetchall()
        return rows[::-1]
