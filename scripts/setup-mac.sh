#!/usr/bin/env bash
# Set up the Claude bridge client on macOS.
#   ./scripts/setup-mac.sh ~/Downloads/mac-claude.env    # config file from the host
#   ./scripts/setup-mac.sh                               # asks for URL and token
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG_DIR="$HOME/.claude-bridge"
ENV_FILE="$CONFIG_DIR/env"
PYTHON="$REPO/.venv/bin/python"

# 1. Python 3.12+
if [ ! -x "$PYTHON" ]; then
    base=""
    for candidate in python3.13 python3.12 python3.14 python3; do
        if command -v "$candidate" >/dev/null 2>&1 &&
            "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
            base="$candidate"
            break
        fi
    done
    if [ -z "$base" ]; then
        echo "Python 3.12 or newer is required (brew install python@3.13)." >&2
        exit 1
    fi
    "$base" -m venv "$REPO/.venv"
fi
echo "Installing dependencies..."
"$PYTHON" -m pip install --quiet --disable-pip-version-check -e "$REPO"

# 2. Client config, readable only by you
mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"
umask 077
if [ $# -ge 1 ]; then
    cp "$1" "$ENV_FILE"
    echo "Config installed. Delete the original: $1"
elif [ ! -f "$ENV_FILE" ]; then
    read -r -p "Bridge URL (http://host.tailnet.ts.net:8787): " url
    read -r -p "Agent id [mac-claude]: " agent
    read -r -s -p "Token: " token
    echo
    printf 'BRIDGE_URL=%s\nBRIDGE_AGENT_ID=%s\nBRIDGE_TOKEN=%s\n' "$url" "${agent:-mac-claude}" "$token" >"$ENV_FILE"
fi
chmod 600 "$ENV_FILE"

# 3. Register the MCP server with Claude Code for every project
claude_bin="$(command -v claude || true)"
if [ -z "$claude_bin" ]; then
    for candidate in "$HOME"/.local/bin/claude "$HOME"/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude; do
        if [ -x "$candidate" ]; then claude_bin="$candidate"; fi
    done
fi
if [ -n "$claude_bin" ]; then
    "$claude_bin" mcp remove --scope user claude-bridge >/dev/null 2>&1 || true
    "$claude_bin" mcp add --scope user claude-bridge -- "$PYTHON" -P -m bridge_mcp.server
else
    echo "Claude Code CLI not found. Add this to ~/.claude.json:"
    printf '{"mcpServers": {"claude-bridge": {"type": "stdio", "command": "%s", "args": ["-P", "-m", "bridge_mcp.server"]}}}\n' "$PYTHON"
fi

# 4. Health check
"$PYTHON" -m bridge_mcp.check
echo "Done. Start a new Claude Code session to load the tools."
