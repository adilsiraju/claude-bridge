import sqlite3

from fastapi import APIRouter, Depends

from ..auth import Agent, get_db, require
from ..models import StatusIn
from ..services import status
from ..services.common import idempotent

router = APIRouter(prefix="/status")
allowed = require("status")


@router.post("")
def report(body: StatusIn, agent: Agent = Depends(allowed), db: sqlite3.Connection = Depends(get_db)):
    return idempotent(db, agent.id, "report_status", body, lambda: status.report(db, agent.id, body))


@router.get("")
def fetch(
    agent_id: str | None = None,
    agent: Agent = Depends(allowed),
    db: sqlite3.Connection = Depends(get_db),
):
    return status.fetch(db, agent_id)
