"""Shared context: findings and notes, visible to all agents or one."""

import json
import sqlite3

from fastapi import HTTPException

from ..database import new_id, now
from .common import require_agent

PREVIEW = 500


def share(db: sqlite3.Connection, author: str, body) -> dict:
    audience = body.audience
    if audience:
        require_agent(db, audience)
    if body.task_id:
        task = db.execute("SELECT * FROM tasks WHERE id = ?", (body.task_id,)).fetchone()
        if task is None or author not in (task["creator_id"], task["assignee_id"]):
            raise HTTPException(404, "No such task of yours")
        # Task context stays between the two participants unless told otherwise.
        if not audience:
            audience = task["assignee_id"] if author == task["creator_id"] else task["creator_id"]
    context_id, stamp = new_id("ctx"), now()
    db.execute(
        "INSERT INTO shared_context (id, author_id, audience_id, title, content, tags, task_id,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (context_id, author, audience, body.title, body.content, json.dumps(body.tags),
         body.task_id, stamp),
    )
    return {"context_id": context_id, "created_at": stamp}


def fetch(
    db: sqlite3.Connection,
    agent_id: str,
    *,
    context_id: str | None,
    query: str | None,
    tag: str | None,
    task_id: str | None,
    author: str | None,
    limit: int,
) -> dict:
    """List entries with a content preview; fetching one by id returns it in full."""
    where = ["(audience_id IS NULL OR audience_id = ? OR author_id = ?)"]
    params: list = [agent_id, agent_id]
    if context_id:
        where.append("id = ?")
        params.append(context_id)
    if query:
        where.append("(instr(lower(title), lower(?)) > 0 OR instr(lower(content), lower(?)) > 0)")
        params += [query, query]
    if tag:
        where.append("EXISTS (SELECT 1 FROM json_each(tags) WHERE value = ?)")
        params.append(tag)
    if task_id:
        where.append("task_id = ?")
        params.append(task_id)
    if author:
        where.append("author_id = ?")
        params.append(author)
    rows = db.execute(
        f"SELECT * FROM shared_context WHERE {' AND '.join(where)} ORDER BY seq DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    if context_id and not rows:
        raise HTTPException(404, "No such context entry")

    entries = []
    for row in rows:
        entry = dict(row)
        del entry["seq"]
        entry["tags"] = json.loads(entry["tags"])
        if not context_id and len(entry["content"]) > PREVIEW:
            entry["content"] = entry["content"][:PREVIEW]
            entry["truncated"] = True
        entries.append(entry)
    return {"entries": entries}
