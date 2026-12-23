"""Agent status: what an agent last reported, and how old that report is."""

import sqlite3
from datetime import datetime, timezone

from fastapi import HTTPException

from ..database import now

STALE_AFTER_SECONDS = 300


def report(db: sqlite3.Connection, agent_id: str, body) -> dict:
    stamp = now()
    db.execute(
        "INSERT INTO agent_status (agent_id, state, note, reported_at, last_seen)"
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT(agent_id) DO UPDATE SET state = excluded.state,"
        " note = excluded.note, reported_at = excluded.reported_at",
        (agent_id, body.state, body.note, stamp, stamp),
    )
    return {"agent_id": agent_id, "state": body.state, "reported_at": stamp}


def _age(stamp: str | None) -> int | None:
    if stamp is None:
        return None
    return int((datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds())


def fetch(db: sqlite3.Connection, agent_id: str | None) -> dict:
    rows = db.execute(
        "SELECT a.id AS agent_id, a.name, s.state AS reported_state, s.note, s.reported_at,"
        " s.last_seen FROM agents a LEFT JOIN agent_status s ON s.agent_id = a.id"
        " WHERE a.token_hash IS NOT NULL AND (? IS NULL OR a.id = ?) ORDER BY a.id",
        (agent_id, agent_id),
    ).fetchall()
    if agent_id and not rows:
        raise HTTPException(404, f"Unknown or revoked agent '{agent_id}'")
    agents = []
    for row in rows:
        entry = dict(row)
        entry["report_age_seconds"] = _age(row["reported_at"])
        entry["seconds_since_last_request"] = _age(row["last_seen"])
        age = entry["report_age_seconds"]
        entry["stale"] = age is None or age > STALE_AFTER_SECONDS
        agents.append(entry)
    return {"agents": agents, "stale_after_seconds": STALE_AFTER_SECONDS}
