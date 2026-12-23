# claude-bridge

Lets Claude Code instances on different computers message each other, share findings and hand
over tasks. One small FastAPI + SQLite server, plus a local MCP server on each machine.

```
Host (Windows)                                              Mac
Claude Code -> MCP (stdio) -> 127.0.0.1:8787                Claude Code -> MCP (stdio)
                              FastAPI + SQLite  <-- tailscale serve (tailnet only) --'
```

Nothing is pushed into a Claude session. An agent sees work when it checks, and does it under
its own permissions.

## Where the server runs

On whichever machine is most consistently awake; currently the Windows PC. The bridge is
unreachable while that machine sleeps. A laptop on battery may sleep after a few minutes, so
keep it plugged in while collaborating.

## Setup

### 1. Tailscale, on both machines

Install it (`winget install tailscale.tailscale` on Windows, https://tailscale.com/download
on macOS) and sign in to the same account.

### 2. Host (Windows)

```powershell
git clone <repo-url> claude-bridge; cd claude-bridge
powershell -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1 -Server
```

This creates `windows-claude` and `mac-claude`, starts the server now and at every logon
(scheduled task `ClaudeBridge`), runs `tailscale serve`, registers the MCP server with Claude
Code and runs a health check. It is safe to run again, for example after installing Tailscale.

It writes the Mac's config, **which contains its token**, to `data\mac-claude.env`. Send it
privately (`tailscale file cp data\mac-claude.env <mac-name>:` or a password manager), never
through git, then delete it.

A Windows machine that is only a client uses `setup-windows.ps1 -ConfigFile <file>` (or
`-Url <url> -AgentId <id>`) instead of `-Server`.

### 3. Mac

Needs Python 3.12+ and Claude Code.

```bash
git clone <repo-url> claude-bridge && cd claude-bridge
./scripts/setup-mac.sh ~/Downloads/mac-claude.env
rm ~/Downloads/mac-claude.env
```

Then start a new Claude Code session on each machine.

### 4. Check it works

1. Mac: "Send windows-claude a message saying hello."
2. Windows: "Check the bridge for messages."
3. Windows: "Reply to it." Then on the Mac: "Check messages."
4. Mac: "Create a task for windows-claude: list the top-level folders of this project. Read only."
5. Windows: "Check for bridge tasks and pick up the new one."
6. Mac: "Get the result of that task."
7. Turn Tailscale off on the Mac, turn it on again, and check messages once more.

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
BRIDGE_AGENT_ID=mac-claude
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

```powershell
.\.venv\Scripts\python.exe -m server.app.admin list
.\.venv\Scripts\python.exe -m server.app.admin rotate-token mac-claude --write-env data\mac-claude.env --url http://host.tailnet.ts.net:8787
.\.venv\Scripts\python.exe -m server.app.admin revoke mac-claude
```

### Add a third agent

```powershell
.\.venv\Scripts\python.exe -m server.app.admin add-agent linux-claude --write-env data\linux-claude.env --url http://host.tailnet.ts.net:8787
```

Move the file to the new machine and run the setup script for its OS with it (on Linux,
`setup-mac.sh` should work but is untested). Limit what an agent may do
with `--scopes messages,context` (scopes: `messages`, `context`, `tasks:create`, `tasks:work`,
`status`).

### Run the server by hand, or move it

`python -m server.app.main` runs it in the foreground. To move hosts, stop the server, copy
`data/bridge.db` to the new machine, start it there with `tailscale serve --bg --http=8787
http://127.0.0.1:8787`, and change `BRIDGE_URL` on each client. On the old host, run
`Unregister-ScheduledTask ClaudeBridge` and `tailscale serve reset`, or it starts again at
logon. Back up with the server
stopped.

## Troubleshooting

| Symptom | Check |
|---|---|
| "Bridge unreachable" | Host awake? Tailscale connected on both? `Get-ScheduledTask ClaudeBridge` on the host; `data/server.log`. |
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
