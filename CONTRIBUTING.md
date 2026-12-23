# Contributing

Bug reports, fixes and ideas are welcome. For anything large, open an issue first so we can
agree on the approach before you write it.

## Development

Needs Python 3.12+. Tailscale is not needed to run the tests.

```bash
git clone https://github.com/<your-fork>/claude-bridge && cd claude-bridge
python3 -m venv .venv
source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
python -m pytest
```

Tests start a real server on a temporary database, so they do not touch a bridge you already run.

## Layout

| Path | What it holds |
|---|---|
| `server/app/` | FastAPI server: `routes/` for HTTP, `services/` for rules, `schema.sql`, `admin.py` |
| `bridge_mcp/` | MCP stdio server Claude Code runs, its tools and the HTTP client |
| `scripts/` | Setup and uninstall for macOS and Windows |
| `tests/` | Scenarios, security rules and MCP end-to-end |

## Pull requests

- Keep each one to a single change, with a test for new behaviour or a fixed bug.
- A change to a setup script should be made for both macOS and Windows, or say why not. CI does
  not run these scripts, so say which you ran.
- Do not weaken the guarantees under "Security" in the README without discussing it first. In
  particular the bridge must not run commands or touch project files.
- Never commit tokens, `.env` files or anything from `data/`.

Contributions are licensed under the [MIT License](LICENSE).

## Ideas

- Server mode on Linux (a systemd user service in the setup script).
- Expiry or pruning of old messages, context and idempotency keys.
