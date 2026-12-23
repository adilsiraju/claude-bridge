"""Shared helpers for services."""

import hashlib
import json
import sqlite3
from collections.abc import Callable

from fastapi import HTTPException

from ..database import now, transaction


def idempotent(
    db: sqlite3.Connection,
    agent_id: str,
    operation: str,
    body,
    action: Callable[[], dict],
) -> dict:
    """Run a write once per (agent, request_id); a retry gets the original response.

    Key check, write and key insert share one transaction, so a failed action
    records nothing and concurrent retries cannot both run.
    """
    fingerprint = hashlib.sha256(
        f"{operation}\n{body.model_dump_json(exclude={'request_id'})}".encode()
    ).hexdigest()
    with transaction(db):
        seen = db.execute(
            "SELECT fingerprint, response FROM idempotency_keys WHERE agent_id = ? AND request_id = ?",
            (agent_id, body.request_id),
        ).fetchone()
        if seen:
            if seen["fingerprint"] != fingerprint:
                raise HTTPException(409, "request_id was already used for a different request")
            return json.loads(seen["response"])
        response = action()
        db.execute(
            "INSERT INTO idempotency_keys VALUES (?, ?, ?, ?, ?)",
            (agent_id, body.request_id, fingerprint, json.dumps(response), now()),
        )
        return response


def require_agent(db: sqlite3.Connection, agent_id: str) -> None:
    row = db.execute(
        "SELECT 1 FROM agents WHERE id = ? AND token_hash IS NOT NULL", (agent_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"Unknown or revoked agent '{agent_id}'")
