"""Task lifecycle.

pending -> claimed -> in_progress <-> blocked -> completed | failed
The creator may cancel; the claimer may release back to pending.

Every function that writes must run inside a transaction. Each change appends a
task event and posts a message to the other agent, so polling messages is enough
to follow a task.
"""

import sqlite3

from fastapi import HTTPException

from ..database import new_id, now
from . import messages
from .common import require_agent

HELD = ("claimed", "in_progress", "blocked")
TERMINAL = ("completed", "failed", "cancelled")
NOTIFY_LIMIT = 2_000
EVENT_NOTE_CHARS = 10_000


def _get(db: sqlite3.Connection, agent_id: str, task_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM tasks WHERE id = ? AND (creator_id = ? OR assignee_id = ?)",
        (task_id, agent_id, agent_id),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No such task of yours")
    return row


def _public(row: sqlite3.Row) -> dict:
    task = dict(row)
    task["task_id"] = task.pop("id")
    return task


def _set(db: sqlite3.Connection, task_id: str, **changes) -> None:
    changes["updated_at"] = now()
    assignments = ", ".join(f"{column} = ?" for column in changes)  # column names are ours
    db.execute(
        f"UPDATE tasks SET {assignments}, version = version + 1 WHERE id = ?",
        (*changes.values(), task_id),
    )


def _record(db: sqlite3.Connection, actor: str, task_id: str, event: str, note: str | None) -> dict:
    task = _get(db, actor, task_id)
    db.execute(
        "INSERT INTO task_events (task_id, agent_id, event, status, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (task_id, actor, event, task["status"], note, now()),
    )
    other = task["assignee_id"] if actor == task["creator_id"] else task["creator_id"]
    body = f"Task {task_id} \"{task['title']}\": {event} (status: {task['status']})"
    if note:
        body += "\n\n" + note[:NOTIFY_LIMIT]
        if len(note) > NOTIFY_LIMIT:
            body += f"\n\n[truncated; list_tasks(task_id=\"{task_id}\") has the full text]"
    messages.insert(
        db, sender=actor, recipient=other, conversation_id=task["conversation_id"],
        body=body, kind="task_event", subject=task["title"], task_id=task_id,
    )
    return _public(task)


def create(db: sqlite3.Connection, creator: str, body) -> dict:
    if body.to == creator:
        raise HTTPException(422, "Assign tasks to another agent")
    require_agent(db, body.to)
    scopes = db.execute("SELECT scopes FROM agents WHERE id = ?", (body.to,)).fetchone()["scopes"]
    if "tasks:work" not in scopes.split():
        raise HTTPException(422, f"Agent '{body.to}' is not permitted to work on tasks")
    if body.conversation_id:
        messages.get_conversation_for(db, body.conversation_id, creator, body.to)
        conversation_id = body.conversation_id
    else:
        conversation_id = messages.new_conversation(db, creator, body.to, body.title)

    task_id, stamp = new_id("task"), now()
    db.execute(
        "INSERT INTO tasks (id, creator_id, assignee_id, conversation_id, title, description,"
        " constraints, priority, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
        (task_id, creator, body.to, conversation_id, body.title, body.description,
         body.constraints, body.priority, stamp, stamp),
    )
    note = body.description
    if body.constraints:
        note = f"Constraints: {body.constraints}\n\n{note}"
    return _record(db, creator, task_id, "created", note)


def claim(db: sqlite3.Connection, agent_id: str, task_id: str, body) -> dict:
    task = _get(db, agent_id, task_id)
    if task["assignee_id"] != agent_id:
        raise HTTPException(403, "Only the assignee can claim this task")

    # Conditional update: only one claimer can move a task out of 'pending'.
    stamp = now()
    won = db.execute(
        "UPDATE tasks SET status = 'claimed', claimed_by_session = ?, claimed_at = ?,"
        " updated_at = ?, version = version + 1"
        " WHERE id = ? AND assignee_id = ? AND status = 'pending'",
        (body.session_id, stamp, stamp, task_id, agent_id),
    ).rowcount
    if won:
        return _record(db, agent_id, task_id, "claimed", None)

    task = _get(db, agent_id, task_id)
    if task["status"] in TERMINAL:
        raise HTTPException(409, f"Task is already {task['status']}")
    if task["claimed_by_session"] == body.session_id:
        # Retries are answered by the idempotency key, so this is a second deliberate
        # claim, possibly by a subagent sharing the session.
        raise HTTPException(
            409, "This session already holds the task. Continue that work; do not start it again."
        )
    if not body.takeover:
        raise HTTPException(
            409,
            "Task is already claimed by another session. Do not work on it unless the user "
            "confirms that session is gone; then claim with takeover=true.",
        )
    _set(db, task_id, claimed_by_session=body.session_id)
    return _record(db, agent_id, task_id, "taken over by a new session", None)


def _require_holder(task: sqlite3.Row, agent_id: str, session_id: str, force: bool = False) -> None:
    if task["assignee_id"] != agent_id or task["status"] not in HELD:
        raise HTTPException(409, f"You do not hold this task (status: {task['status']}); claim it first")
    if task["claimed_by_session"] != session_id and not force:
        raise HTTPException(409, "Task is held by another session of this agent")


def update(db: sqlite3.Connection, agent_id: str, task_id: str, body) -> dict:
    task = _get(db, agent_id, task_id)
    if body.status == "cancelled":
        if task["creator_id"] != agent_id:
            raise HTTPException(403, "Only the creator can cancel a task")
        if task["status"] in TERMINAL:
            raise HTTPException(409, f"Task is already {task['status']}")
        _set(db, task_id, status="cancelled", claimed_by_session=None, completed_at=now())
        return _record(db, agent_id, task_id, "cancelled", body.note)

    if body.status == "pending":
        _require_holder(task, agent_id, body.session_id, body.force)
        _set(db, task_id, status="pending", claimed_by_session=None, claimed_at=None)
        return _record(db, agent_id, task_id, "released", body.note)

    if body.status is None and body.note is None:
        raise HTTPException(422, "Give a status, a note, or both")
    _require_holder(task, agent_id, body.session_id)
    _set(db, task_id, status=body.status or task["status"])
    return _record(db, agent_id, task_id, "progress", body.note)


def complete(db: sqlite3.Connection, agent_id: str, task_id: str, body) -> dict:
    task = _get(db, agent_id, task_id)
    _require_holder(task, agent_id, body.session_id)
    _set(db, task_id, status=body.outcome, result=body.result, completed_at=now())
    return _record(db, agent_id, task_id, body.outcome, body.result)


def listing(
    db: sqlite3.Connection, agent_id: str, *, status: str | None, role: str, limit: int
) -> dict:
    where, params = [], []
    if role == "assigned":
        where.append("assignee_id = ?")
        params.append(agent_id)
    elif role == "created":
        where.append("creator_id = ?")
        params.append(agent_id)
    else:
        where.append("(assignee_id = ? OR creator_id = ?)")
        params += [agent_id, agent_id]
    if status == "active":
        where.append(f"status IN ({', '.join('?' * len(HELD))})")
        params += HELD
    elif status:
        where.append("status = ?")
        params.append(status)
    rows = db.execute(
        "SELECT id AS task_id, title, status, priority, creator_id, assignee_id, created_at,"
        f" updated_at FROM tasks WHERE {' AND '.join(where)} ORDER BY updated_at DESC LIMIT ?",
        (*params, limit),
    ).fetchall()
    return {"tasks": [dict(r) for r in rows]}


def detail(db: sqlite3.Connection, agent_id: str, task_id: str) -> dict:
    task = _public(_get(db, agent_id, task_id))
    events = db.execute(
        "SELECT agent_id, event, status, note, created_at FROM task_events"
        " WHERE task_id = ? ORDER BY seq",
        (task_id,),
    ).fetchall()
    # The description and result are already in the task; do not send them twice.
    task["events"] = [dict(e) for e in events]
    for event in task["events"]:
        if event["event"] in ("created", "completed", "failed"):
            del event["note"]
    budget = EVENT_NOTE_CHARS
    for event in reversed(task["events"]):  # newest notes are kept whole
        note = event.get("note")
        if note:
            if len(note) > budget:
                event["note"] = note[:budget] + " [truncated]"
            budget = max(0, budget - len(note))
    return task
