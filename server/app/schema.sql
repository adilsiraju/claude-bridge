CREATE TABLE IF NOT EXISTS agents (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    token_hash  TEXT UNIQUE,               -- SHA-256 of the token; NULL once revoked
    scopes      TEXT NOT NULL,             -- space separated
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    agent_a     TEXT NOT NULL REFERENCES agents(id),
    agent_b     TEXT NOT NULL REFERENCES agents(id),
    subject     TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id                  TEXT PRIMARY KEY,
    creator_id          TEXT NOT NULL REFERENCES agents(id),
    assignee_id         TEXT NOT NULL REFERENCES agents(id),
    conversation_id     TEXT NOT NULL REFERENCES conversations(id),
    title               TEXT NOT NULL,
    description         TEXT NOT NULL,
    constraints         TEXT,
    priority            TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN
                          ('pending','claimed','in_progress','blocked','completed','failed','cancelled')),
    claimed_by_session  TEXT,
    result              TEXT,
    version             INTEGER NOT NULL DEFAULT 1,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    claimed_at          TEXT,
    completed_at        TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_assignee ON tasks(assignee_id, status);
CREATE INDEX IF NOT EXISTS idx_tasks_creator ON tasks(creator_id, status);

CREATE TABLE IF NOT EXISTS messages (
    seq              INTEGER PRIMARY KEY AUTOINCREMENT,
    id               TEXT NOT NULL UNIQUE,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id),
    sender_id        TEXT NOT NULL REFERENCES agents(id),
    recipient_id     TEXT NOT NULL REFERENCES agents(id),
    kind             TEXT NOT NULL CHECK (kind IN ('message','task_event')),
    subject          TEXT,
    body             TEXT NOT NULL,
    reply_to         TEXT REFERENCES messages(id),
    task_id          TEXT REFERENCES tasks(id),
    created_at       TEXT NOT NULL,
    read_at          TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_unread ON messages(recipient_id, read_at, seq);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_messages_task ON messages(task_id, seq);

CREATE TABLE IF NOT EXISTS shared_context (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    id           TEXT NOT NULL UNIQUE,
    author_id    TEXT NOT NULL REFERENCES agents(id),
    audience_id  TEXT REFERENCES agents(id),   -- NULL: visible to every agent
    title        TEXT NOT NULL,
    content      TEXT NOT NULL,
    tags         TEXT NOT NULL,                -- JSON array
    task_id      TEXT REFERENCES tasks(id),
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_events (
    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     TEXT NOT NULL REFERENCES tasks(id),
    agent_id    TEXT NOT NULL REFERENCES agents(id),
    event       TEXT NOT NULL,
    status      TEXT NOT NULL,
    note        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, seq);

CREATE TABLE IF NOT EXISTS agent_status (
    agent_id     TEXT PRIMARY KEY REFERENCES agents(id),
    state        TEXT CHECK (state IN ('online','busy','idle','offline')),
    note         TEXT,
    reported_at  TEXT,
    last_seen    TEXT
);

CREATE TABLE IF NOT EXISTS idempotency_keys (
    agent_id      TEXT NOT NULL REFERENCES agents(id),
    request_id    TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    response      TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (agent_id, request_id)
);
