import sqlite3

from fastapi import APIRouter, Depends

from .. import __version__
from ..auth import Agent, authenticate, get_db

router = APIRouter()


@router.get("/health")
def health(agent: Agent = Depends(authenticate), db: sqlite3.Connection = Depends(get_db)):
    unread = db.execute(
        "SELECT COUNT(*) FROM messages WHERE recipient_id = ? AND read_at IS NULL", (agent.id,)
    ).fetchone()[0]
    pending = db.execute(
        "SELECT COUNT(*) FROM tasks WHERE assignee_id = ? AND status = 'pending'", (agent.id,)
    ).fetchone()[0]
    return {
        "status": "ok",
        "version": __version__,
        "agent_id": agent.id,
        "unread_messages": unread,
        "pending_tasks": pending,
    }
