import sqlite3

from fastapi import APIRouter, Depends, Query

from ..auth import Agent, get_db, require
from ..models import ContextIn
from ..services import context
from ..services.common import idempotent

router = APIRouter(prefix="/context")
allowed = require("context")


@router.post("")
def share(body: ContextIn, agent: Agent = Depends(allowed), db: sqlite3.Connection = Depends(get_db)):
    return idempotent(db, agent.id, "share_context", body, lambda: context.share(db, agent.id, body))


@router.get("")
def fetch(
    context_id: str | None = None,
    query: str | None = Query(None, max_length=200),
    tag: str | None = None,
    task_id: str | None = None,
    author: str | None = None,
    limit: int = Query(10, ge=1, le=50),
    agent: Agent = Depends(allowed),
    db: sqlite3.Connection = Depends(get_db),
):
    return context.fetch(
        db, agent.id, context_id=context_id, query=query, tag=tag,
        task_id=task_id, author=author, limit=limit,
    )
