"""Per-agent bearer tokens and scopes."""

import hashlib
import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, HTTPException, Request

from .database import connect, now

SCOPES = ("messages", "context", "tasks:create", "tasks:work", "status")


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    scopes: frozenset[str]


def generate_token() -> str:
    return "cbr_" + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def get_db(request: Request):
    conn = connect(request.app.state.settings.db_path)
    try:
        yield conn
    finally:
        conn.close()


def resolve_token(db_path: Path, header: str) -> Agent | None:
    """Look up the Authorization header and note that the agent was seen."""
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return None
    db = connect(db_path)
    try:
        row = db.execute(
            "SELECT id, name, scopes FROM agents WHERE token_hash = ?", (hash_token(token),)
        ).fetchone()
        if row is None:
            return None
        try:  # best effort: a busy database must not fail an otherwise good request
            db.execute("PRAGMA busy_timeout = 500")
            db.execute(
                "INSERT INTO agent_status (agent_id, last_seen) VALUES (?, ?) "
                "ON CONFLICT(agent_id) DO UPDATE SET last_seen = excluded.last_seen",
                (row["id"], now()),
            )
        except sqlite3.OperationalError:
            pass
        return Agent(row["id"], row["name"], frozenset(row["scopes"].split()))
    finally:
        db.close()


def authenticate(request: Request) -> Agent:
    # Set by the middleware, which rejects bad tokens before routing or body parsing.
    return request.state.agent


def require(*scopes: str):
    """Allow agents holding any one of the scopes."""

    def check(agent: Agent = Depends(authenticate)) -> Agent:
        if not agent.scopes.intersection(scopes):
            raise HTTPException(403, f"Agent '{agent.id}' lacks the '{' or '.join(scopes)}' permission")
        return agent

    return check
