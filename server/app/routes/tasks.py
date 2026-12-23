import sqlite3
from typing import Literal

from fastapi import APIRouter, Depends, Query

from ..auth import Agent, authenticate, get_db, require
from ..models import ClaimIn, TaskCompleteIn, TaskIn, TaskUpdateIn
from ..services import tasks
from ..services.common import idempotent

router = APIRouter(prefix="/tasks")
reader = require("tasks:create", "tasks:work")

Status = Literal[
    "pending", "active", "claimed", "in_progress", "blocked", "completed", "failed", "cancelled"
]


@router.post("")
def create(
    body: TaskIn,
    agent: Agent = Depends(require("tasks:create")),
    db: sqlite3.Connection = Depends(get_db),
):
    return idempotent(db, agent.id, "create_task", body, lambda: tasks.create(db, agent.id, body))


@router.get("")
def listing(
    status: Status | None = None,
    role: Literal["assigned", "created", "all"] = "all",
    limit: int = Query(20, ge=1, le=100),
    agent: Agent = Depends(reader),
    db: sqlite3.Connection = Depends(get_db),
):
    return tasks.listing(db, agent.id, status=status, role=role, limit=limit)


@router.get("/{task_id}")
def detail(task_id: str, agent: Agent = Depends(reader), db: sqlite3.Connection = Depends(get_db)):
    return tasks.detail(db, agent.id, task_id)


@router.post("/{task_id}/claim")
def claim(
    task_id: str,
    body: ClaimIn,
    agent: Agent = Depends(require("tasks:work")),
    db: sqlite3.Connection = Depends(get_db),
):
    return idempotent(
        db, agent.id, f"claim_task {task_id}", body,
        lambda: tasks.claim(db, agent.id, task_id, body),
    )


@router.post("/{task_id}/update")
def update(
    task_id: str,
    body: TaskUpdateIn,
    # No single scope: creators cancel with tasks:create, claimers update with tasks:work.
    agent: Agent = Depends(authenticate),
    db: sqlite3.Connection = Depends(get_db),
):
    require("tasks:create" if body.status == "cancelled" else "tasks:work")(agent)
    return idempotent(
        db, agent.id, f"update_task {task_id}", body,
        lambda: tasks.update(db, agent.id, task_id, body),
    )


@router.post("/{task_id}/complete")
def complete(
    task_id: str,
    body: TaskCompleteIn,
    agent: Agent = Depends(require("tasks:work")),
    db: sqlite3.Connection = Depends(get_db),
):
    return idempotent(
        db, agent.id, f"complete_task {task_id}", body,
        lambda: tasks.complete(db, agent.id, task_id, body),
    )
