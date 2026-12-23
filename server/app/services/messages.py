"""Messages and conversations. A conversation always has exactly two agents."""

import sqlite3

from fastapi import HTTPException

from ..database import new_id, now
from .common import require_agent

COLUMNS = (
    "id, conversation_id, sender_id, recipient_id, kind, subject, body, "
    "reply_to, task_id, created_at, read_at"
)
# Keeps one tool result within what Claude Code will accept.
RESPONSE_CHARS = 40_000


def _within_budget(rows: list) -> list:
    """The leading rows whose bodies fit the budget; always at least one."""
    used, kept = 0, []
    for row in rows:
        used += len(row["body"])
        if kept and used > RESPONSE_CHARS:
            break
        kept.append(row)
    return kept


def get_conversation_for(db: sqlite3.Connection, conversation_id: str, a: str, b: str):
    row = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    if row is None or {row["agent_a"], row["agent_b"]} != {a, b}:
        raise HTTPException(404, "No such conversation between these agents")
    return row


def new_conversation(db: sqlite3.Connection, a: str, b: str, subject: str | None) -> str:
    conversation_id, stamp = new_id("conv"), now()
    db.execute(
        "INSERT INTO conversations VALUES (?, ?, ?, ?, ?, ?)",
        (conversation_id, a, b, subject, stamp, stamp),
    )
    return conversation_id


def insert(
    db: sqlite3.Connection,
    *,
    sender: str,
    recipient: str,
    conversation_id: str,
    body: str,
    kind: str = "message",
    subject: str | None = None,
    reply_to: str | None = None,
    task_id: str | None = None,
) -> dict:
    message_id, stamp = new_id("msg"), now()
    db.execute(
        "INSERT INTO messages (id, conversation_id, sender_id, recipient_id, kind, subject, body,"
        " reply_to, task_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (message_id, conversation_id, sender, recipient, kind, subject, body,
         reply_to, task_id, stamp),
    )
    db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (stamp, conversation_id))
    return {"message_id": message_id, "conversation_id": conversation_id, "created_at": stamp}


def send(db: sqlite3.Connection, sender: str, body) -> dict:
    """Store a message. Must run inside a transaction."""
    if body.to == sender:
        raise HTTPException(422, "Cannot send a message to yourself")
    require_agent(db, body.to)
    conversation_id, task_id = body.conversation_id, body.task_id

    if body.reply_to:
        original = db.execute(
            "SELECT * FROM messages WHERE id = ?", (body.reply_to,)
        ).fetchone()
        if original is None or {original["sender_id"], original["recipient_id"]} != {sender, body.to}:
            raise HTTPException(404, "reply_to is not a message between these agents")
        if conversation_id and conversation_id != original["conversation_id"]:
            raise HTTPException(422, "reply_to belongs to a different conversation")
        conversation_id = original["conversation_id"]
        task_id = task_id or original["task_id"]

    if task_id:
        task = db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if task is None or {task["creator_id"], task["assignee_id"]} != {sender, body.to}:
            raise HTTPException(404, "No such task between these agents")
        conversation_id = conversation_id or task["conversation_id"]

    if conversation_id:
        get_conversation_for(db, conversation_id, sender, body.to)
    else:
        conversation_id = new_conversation(db, sender, body.to, body.subject)

    return insert(
        db, sender=sender, recipient=body.to, conversation_id=conversation_id, body=body.body,
        subject=body.subject, reply_to=body.reply_to, task_id=task_id,
    )


def unread(db: sqlite3.Connection, agent_id: str, limit: int, after: str | None = None) -> dict:
    where = "FROM messages WHERE recipient_id = ? AND read_at IS NULL"
    total = db.execute(f"SELECT COUNT(*) {where}", (agent_id,)).fetchone()[0]
    latest = db.execute(f"SELECT id {where} ORDER BY seq DESC LIMIT 1", (agent_id,)).fetchone()
    params: list = [agent_id]
    if after:
        where += " AND seq > (SELECT seq FROM messages WHERE id = ?)"
        params.append(after)
    rows = db.execute(f"SELECT {COLUMNS} {where} ORDER BY seq LIMIT ?", (*params, limit)).fetchall()
    return {
        "unread_total": total,
        "latest_unread_id": latest["id"] if latest else None,
        "messages": [dict(r) for r in _within_budget(rows)],
    }


def history(
    db: sqlite3.Connection,
    agent_id: str,
    *,
    conversation_id: str | None,
    task_id: str | None,
    with_agent: str | None,
    before: str | None,
    limit: int,
) -> dict:
    """The newest `limit` matching messages, oldest first. Only the caller's own traffic."""
    where = ["(sender_id = ? OR recipient_id = ?)"]
    params: list = [agent_id, agent_id]
    if conversation_id:
        where.append("conversation_id = ?")
        params.append(conversation_id)
    if task_id:
        where.append("task_id = ?")
        params.append(task_id)
    if with_agent:
        where.append("(sender_id = ? OR recipient_id = ?)")
        params += [with_agent, with_agent]
    if before:
        where.append("seq < (SELECT seq FROM messages WHERE id = ?)")
        params.append(before)
    rows = db.execute(
        f"SELECT {COLUMNS} FROM messages WHERE {' AND '.join(where)} ORDER BY seq DESC LIMIT ?",
        (*params, limit + 1),
    ).fetchall()
    kept = _within_budget(rows[:limit])
    return {"has_more": len(rows) > len(kept), "messages": [dict(r) for r in reversed(kept)]}


def mark_read(db: sqlite3.Connection, agent_id: str, message_id: str) -> dict:
    """Idempotent: the first read time is kept."""
    db.execute(
        "UPDATE messages SET read_at = COALESCE(read_at, ?) WHERE id = ? AND recipient_id = ?",
        (now(), message_id, agent_id),
    )
    row = db.execute(
        "SELECT id, read_at FROM messages WHERE id = ? AND recipient_id = ?", (message_id, agent_id)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such message addressed to you")
    return {"message_id": row["id"], "read_at": row["read_at"]}
