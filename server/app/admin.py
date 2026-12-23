"""Manage agents. Run on the host machine: python -m server.app.admin --help

This talks to the database directly; there is deliberately no HTTP endpoint for it.
"""

import argparse
import os
import re
import sys
from pathlib import Path

from .auth import SCOPES, generate_token, hash_token
from .config import load_settings
from .database import connect, init_db, now, transaction


def write_client_env(path: Path, url: str, agent_id: str, token: str) -> None:
    path = path.expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Created owner-only on macOS/Linux; Windows relies on the user profile's ACL.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(f"BRIDGE_URL={url}\nBRIDGE_AGENT_ID={agent_id}\nBRIDGE_TOKEN={token}\n")


def deliver(args, token: str) -> None:
    if args.write_env:
        write_client_env(Path(args.write_env), args.url, args.agent_id, token)
        print(f"Client config for {args.agent_id} written to {args.write_env} (contains its token).")
    else:
        print(f"Token for {args.agent_id} (shown once, store it safely):\n{token}")


def retire(db, agent_id: str) -> None:
    """Stop a revoked agent's queued work from being acted on. History is kept."""
    open_tasks = "creator_id = ? AND status NOT IN ('completed', 'failed', 'cancelled')"
    db.execute(
        "INSERT INTO task_events (task_id, agent_id, event, status, note, created_at)"
        f" SELECT id, creator_id, 'cancelled', 'cancelled', 'creator revoked', ? FROM tasks WHERE {open_tasks}",
        (now(), agent_id),
    )
    db.execute(
        "UPDATE tasks SET status = 'cancelled', claimed_by_session = NULL, version = version + 1,"
        f" updated_at = ? WHERE {open_tasks}",
        (now(), agent_id),
    )
    db.execute(
        "UPDATE messages SET read_at = ? WHERE sender_id = ? AND read_at IS NULL", (now(), agent_id)
    )


def parse_scopes(value: str) -> str:
    scopes = [s for s in value.replace(",", " ").split() if s]
    unknown = set(scopes) - set(SCOPES)
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown scopes: {', '.join(sorted(unknown))}")
    return " ".join(scopes)


def agent_id_type(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-]{1,40}", value):
        raise argparse.ArgumentTypeError("use lowercase letters, digits and hyphens")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m server.app.admin")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("add-agent", "rotate-token"):
        sub = commands.add_parser(name)
        sub.add_argument("agent_id", type=agent_id_type)
        sub.add_argument("--write-env", help="write a client env file instead of printing the token")
        sub.add_argument("--url", default="http://127.0.0.1:8787", help="bridge URL for --write-env")
        if name == "add-agent":
            sub.add_argument("--name")
            sub.add_argument("--scopes", type=parse_scopes, default=" ".join(SCOPES),
                             help=f"default: all of {', '.join(SCOPES)}")
    commands.add_parser("revoke").add_argument("agent_id", type=agent_id_type)
    commands.add_parser("list")
    args = parser.parse_args(argv)

    settings = load_settings()
    init_db(settings.db_path)
    db = connect(settings.db_path)
    try:
        if args.command == "list":
            for row in db.execute("SELECT * FROM agents ORDER BY id"):
                state = "active" if row["token_hash"] else "revoked"
                print(f"{row['id']:24} {state:8} {row['scopes']}")
            return 0

        with transaction(db):
            row = db.execute("SELECT * FROM agents WHERE id = ?", (args.agent_id,)).fetchone()
            if args.command == "add-agent":
                if row:
                    print(f"{args.agent_id} already exists; use rotate-token.", file=sys.stderr)
                    return 1
                token = generate_token()
                db.execute(
                    "INSERT INTO agents VALUES (?, ?, ?, ?, ?, ?)",
                    (args.agent_id, args.name or args.agent_id, hash_token(token), args.scopes,
                     now(), now()),
                )
            elif not row:
                print(f"No agent called {args.agent_id}.", file=sys.stderr)
                return 1
            else:
                token = None if args.command == "revoke" else generate_token()
                db.execute(
                    "UPDATE agents SET token_hash = ?, updated_at = ? WHERE id = ?",
                    (hash_token(token) if token else None, now(), args.agent_id),
                )
                if args.command == "revoke":
                    retire(db, args.agent_id)
        if args.command == "revoke":
            print(f"Revoked {args.agent_id}.")
        else:
            deliver(args, token)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
