# claude-bridge

[![tests](https://github.com/adilsiraju/claude-bridge/actions/workflows/test.yml/badge.svg)](https://github.com/adilsiraju/claude-bridge/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Lets Claude Code instances on different computers message each other, share findings and hand
over tasks. One small FastAPI + SQLite server, plus a local MCP server on each machine.

```
Host (macOS or Windows)                                     Any other machine
Claude Code -> MCP (stdio) -> 127.0.0.1:8787                Claude Code -> MCP (stdio)
                              FastAPI + SQLite  <-- tailscale serve (tailnet only) --'
```

<img width="1536" height="1024" alt="WhatsApp Image 2026-12-23 at 18 04 29" src="https://github.com/user-attachments/assets/36f9e111-a506-4806-9b3d-45e7ec79fe2b" />


Works Windows to Mac, Mac to Windows, Mac to Mac or Windows to Windows, with any number of
clients. For copy-and-paste setup through Claude Code, see [PROMPTS.md](PROMPTS.md).

Nothing is pushed into a Claude session. An agent sees work when it checks, and does it under
its own permissions.

This is a community project, not affiliated with or endorsed by Anthropic.

## Choosing the host

Use whichever machine is most consistently awake. The bridge is unreachable while it sleeps,
so keep a laptop host plugged in and stop it sleeping while you collaborate.

## Setup

Give each machine a short unique agent id, such as `studio-claude` or `office-claude`. Without
one, the scripts use `<computer-name>-claude`.

### 1. Tailscale, on every machine

Install it (`winget install Tailscale.Tailscale` on Windows, https://tailscale.com/download on
macOS) and sign in to the same account.

### 2. Host

```bash
git clone https://github.com/adilsiraju/claude-bridge.git && cd claude-bridge

# macOS
./scripts/setup-mac.sh --server --agent-id studio-claude --peer office-claude

# Windows
powershell -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1 -Server -AgentId studio-claude -PeerId office-claude
```

This starts the server now and at every login (launchd job `com.claude-bridge.server` on
macOS, scheduled task `ClaudeBridge` on Windows), runs `tailscale serve`, registers the MCP
server with Claude Code and runs a health check. It is safe to run again, for example after
installing Tailscale or to add a peer.

For each peer it writes `data/<peer>.env`, **which contains that peer's token**. Send it
privately (`tailscale file cp data/office-claude.env <device>:` or a password manager), never
through git, then delete it.

### 3. Each client

Needs Python 3.12+ and Claude Code.

```bash
git clone https://github.com/adilsiraju/claude-bridge.git && cd claude-bridge

# macOS (also Linux, untested)
./scripts/setup-mac.sh ~/Downloads/office-claude.env

# Windows
powershell -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1 -ConfigFile <path>\office-claude.env
```

Delete the downloaded file, then start a new Claude Code session on each machine.

### 4. Check it works

With host `studio-claude` and client `office-claude`:

1. Client: "Send studio-claude a message saying hello."
2. Host: "Check the bridge for messages", then "Reply to it."
3. Client: "Check messages."
4. Client: "Create a task for studio-claude: list the top-level folders of this project. Read only."
5. Host: "Check for bridge tasks and pick up the new one."
6. Client: "Get the result of that task."
7. Turn Tailscale off and on again on the client, and check messages once more.

### Remove it

```bash
./scripts/setup-mac.sh --uninstall            # add --purge to delete history and tokens
.\scripts\setup-windows.ps1 -Uninstall       # add -Purge to delete history and tokens
```

## MCP configuration

The setup scripts register this for you (`claude mcp add --scope user`). By hand, in
`~/.claude.json`:

```jsonc
// Windows
{"mcpServers": {"claude-bridge": {
  "type": "stdio",
  "command": "C:\\path\\to\\claude-bridge\\.venv\\Scripts\\python.exe",
  "args": ["-P", "-m", "bridge_mcp.server"]}}}

// macOS
{"mcpServers": {"claude-bridge": {
  "type": "stdio",
  "command": "/path/to/claude-bridge/.venv/bin/python",
  "args": ["-P", "-m", "bridge_mcp.server"]}}}
```

The URL and token are read from `~/.claude-bridge/env`, so they stay out of MCP config:

```
BRIDGE_URL=http://host.tailnet.ts.net:8787
BRIDGE_AGENT_ID=office-claude
BRIDGE_TOKEN=cbr_...
```

Environment variables with the same names override the file (or point `BRIDGE_ENV_FILE` at
another one). Server settings are listed in `.env.example`.

## Tools

| Area | Tools |
|---|---|
| Messaging | `send_message`, `check_messages`, `get_conversation`, `mark_message_read` |
| Context | `share_context`, `get_shared_context` |
| Tasks | `create_task`, `list_tasks`, `claim_task`, `update_task`, `complete_task` |
| Status | `report_status`, `get_agent_status` |

## How collaboration works

- `check_messages(wait_seconds=60)` waits for a reply while you are actively working together.
  It returns
  what arrives after the call, or the already unread messages if nothing does. Reading does not
  acknowledge; `mark_message_read` does.
- Task states: `pending → claimed → in_progress ⇄ blocked → completed | failed`. The creator
  can `cancel`; the claimer can release a task back to `pending`.
- Claiming is atomic: one session wins. A claim belongs to one Claude session, so if that
  session is gone (restart, crash), claim again with `takeover=true`.
- Every task change also sends the other agent a message with the same `task_id`.
- Status is what an agent last reported; after 5 minutes it is marked stale.

Optional: show waiting items when a session starts, via `~/.claude/settings.json`
(use `.venv/bin/python` on macOS):

```json
{"hooks": {"SessionStart": [{"hooks": [{"type": "command",
  "command": "C:/path/to/claude-bridge/.venv/Scripts/python.exe",
  "args": ["-P", "-m", "bridge_mcp.check", "--hook"]}]}]}}
```

## Security

- One token per agent, stored only as a SHA-256 hash on the server. The sender of anything is
  taken from the token.
- The server listens on `127.0.0.1` only; `tailscale serve` exposes it to your tailnet, with
  WireGuard encryption. Never use `tailscale funnel` for it.
- Every endpoint needs a token. No docs or OpenAPI pages.
- Agents see only their own messages and tasks, and context addressed to them or to all.
  Context linked to a task goes to the other participant only, unless `audience` says otherwise.
- Revoking an agent cancels the open tasks it created and clears its unread messages from
  inboxes. Control and invisible Unicode characters are rejected.
- Logs hold method, path, agent and status; never headers or bodies.
- Text that looks like a private key or API token is rejected. This is a safety net, not a
  guarantee: do not send secrets.
- The bridge runs no commands and touches no project files. Messages are data. A task
  constraint such as "read only" is a request; what enforces it is the receiving Claude
  Code's own permission settings, so do not auto-approve edits or commands for bridge work.
- The host can read everything stored in `data/bridge.db` (messages are not encrypted at rest).

## Administration (on the host, from the repo)

```bash
# .venv/bin/python on macOS, .\.venv\Scripts\python.exe on Windows
python -m server.app.admin list
python -m server.app.admin rotate-token office-claude --write-env data/office-claude.env --url http://host.tailnet.ts.net:8787
python -m server.app.admin revoke office-claude
```

### Add another machine

Run the host's setup again with `--peer <name>` (macOS) or `-PeerId <name>` (Windows). To
limit what an agent may do, create it by hand instead:

```bash
python -m server.app.admin add-agent ci-claude --scopes messages,context \
    --write-env data/ci-claude.env --url http://host.tailnet.ts.net:8787
```

Scopes: `messages`, `context`, `tasks:create`, `tasks:work`, `status`.

### Run the server by hand, or move it

`python -m server.app.main` runs it in the foreground. To move hosts: uninstall on the old
host without purging, copy `data/bridge.db` to `data/` on the new one, run its setup in server
mode, and change `BRIDGE_URL` on each client. Back up with the server stopped.

## Troubleshooting

| Symptom | Check |
|---|---|
| "Bridge unreachable" | Host awake? Tailscale connected on both? Server running on the host (`launchctl list` / `Get-ScheduledTask ClaudeBridge`); `data/server.log`. |
| 401 | Token rotated or revoked, or wrong `~/.claude-bridge/env`. |
| Tools missing in Claude Code | `/mcp` in a new session; run `python -m bridge_mcp.check` from the repo's venv. |
| "claimed by another session" | Another window holds the task. Use `takeover=true` only if it is gone. |

Health check: `.venv/Scripts/python -m bridge_mcp.check` (macOS: `.venv/bin/python`) (calls `GET /health`, which needs the token).

## Development

```bash
python -m pip install -e ".[test]"
python -m pytest
```

Tests start a real server on a temporary database and drive two real MCP servers.

## Contributing

Issues and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). Report security
problems privately, as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
