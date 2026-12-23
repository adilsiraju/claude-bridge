import sqlite3

from fastapi import APIRouter, Depends, Query

from ..auth import Agent, get_db, require
from ..models import MessageIn
from ..services import messages
from ..services.common import idempotent

router = APIRouter(prefix="/messages")
allowed = require("messages")


@router.post("")
def send(body: MessageIn, agent: Agent = Depends(allowed), db: sqlite3.Connection = Depends(get_db)):
    return idempotent(db, agent.id, "send_message", body, lambda: messages.send(db, agent.id, body))


@router.get("/unread")
def unread(
    limit: int = Query(20, ge=1, le=100),
    after: str | None = None,
    agent: Agent = Depends(allowed),
    db: sqlite3.Connection = Depends(get_db),
):
    return messages.unread(db, agent.id, limit, after)


@router.get("/history")
def history(
    conversation_id: str | None = None,
    task_id: str | None = None,
    with_agent: str | None = None,
    before: str | None = None,
    limit: int = Query(30, ge=1, le=100),
    agent: Agent = Depends(allowed),
    db: sqlite3.Connection = Depends(get_db),
):
    return messages.history(
        db, agent.id, conversation_id=conversation_id, task_id=task_id,
        with_agent=with_agent, before=before, limit=limit,
    )


@router.post("/{message_id}/read")
def mark_read(message_id: str, agent: Agent = Depends(allowed), db: sqlite3.Connection = Depends(get_db)):
    return messages.mark_read(db, agent.id, message_id)
