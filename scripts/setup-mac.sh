#!/usr/bin/env bash
# Set up (or remove) the Claude bridge on macOS, as host or client.
#
#   ./scripts/setup-mac.sh --server --peer office-claude   # host the bridge
#   ./scripts/setup-mac.sh ~/Downloads/macbook-claude.env  # client, with the host's config file
#   ./scripts/setup-mac.sh                                 # client, asks for URL and token
#   ./scripts/setup-mac.sh --uninstall [--purge]           # --purge also deletes database and tokens
#
# Options: --agent-id NAME, --peer NAME (repeatable), --port N.
# Client mode also works on Linux. Server mode uses launchd, so it is macOS only.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${BRIDGE_ENV_FILE:-$HOME/.claude-bridge/env}"
CONFIG_DIR="$(dirname "$ENV_FILE")"
PYTHON="$REPO/.venv/bin/python"
DATA_DIR="$REPO/data"
DOTENV="$REPO/.env"
LABEL="com.claude-bridge.server"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

server=0 uninstall=0 purge=0 agent="" peers="" port="" config=""
need_value() { [ "$2" -ge 2 ] || { echo "$1 needs a value." >&2; exit 2; }; }
while [ $# -gt 0 ]; do
    case "$1" in
        --server) server=1 ;;
        --uninstall) uninstall=1 ;;
        --purge) purge=1 ;;
        --agent-id) need_value "$1" $#; agent="$2"; shift ;;
        --peer) need_value "$1" $#; peers="$peers $2"; shift ;;
        --port) need_value "$1" $#; port="$2"; shift ;;
        -*) echo "Unknown option: $1" >&2; exit 2 ;;
        *) config="$1" ;;
    esac
    shift
done

port_given="$port"
if [ -z "$port" ] && [ -f "$DOTENV" ]; then
    port="$(sed -n 's/^BRIDGE_PORT=\([0-9][0-9]*\).*/\1/p' "$DOTENV" | head -n 1)"
fi
port="${port:-8787}"

find_claude() {
    local found candidate
    found="$(command -v claude || true)"
    if [ -z "$found" ]; then
        for candidate in "$HOME"/.local/bin/claude "$HOME"/.vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude; do
            if [ -x "$candidate" ]; then found="$candidate"; fi
        done
    fi
    printf '%s' "$found"
}

find_tailscale() {
    local found
    found="$(command -v tailscale || true)"
    if [ -z "$found" ] && [ -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]; then
        found=/Applications/Tailscale.app/Contents/MacOS/Tailscale
    fi
    printf '%s' "$found"
}

stop_server() {
    launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
    # bootout returns before the job has gone.
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        launchctl print "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || break
        sleep 0.5
    done
}

claude_bin="$(find_claude)"

if [ "$uninstall" = 1 ]; then
    if [ -f "$PLIST" ]; then
        stop_server
        rm -f "$PLIST"
        tailscale_bin="$(find_tailscale)"
        if [ -n "$tailscale_bin" ]; then "$tailscale_bin" serve --http="$port" off >/dev/null 2>&1 || true; fi
    fi
    if [ -n "$claude_bin" ]; then
        "$claude_bin" mcp remove --scope user claude-bridge >/dev/null 2>&1 || true
    else
        echo 'Remove "claude-bridge" from mcpServers in ~/.claude.json yourself.'
    fi
    rm -f "$ENV_FILE"
    rmdir "$CONFIG_DIR" 2>/dev/null || true
    if [ "$purge" = 1 ]; then
        rm -rf "$DATA_DIR" "$DOTENV"
        echo "Removed, including the database and all tokens."
    else
        echo "Removed. The database is kept in data/ (use --purge to delete it)."
    fi
    exit 0
fi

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

mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"
umask 077

# This machine's agent id: the one given, else the one it already has, else from its name.
if [ -z "$agent" ] && [ -f "$ENV_FILE" ]; then
    agent="$(sed -n 's/^BRIDGE_AGENT_ID=//p' "$ENV_FILE" | head -n 1)"
fi
if [ -z "$agent" ]; then
    name="$(hostname -s | tr '[:upper:]' '[:lower:]' | tr -c 'a-z0-9\n' '-' | cut -c1-30 | sed 's/^-*//; s/-*$//')"
    agent="${name:-mac}-claude"
fi

cd_repo_admin() { (cd "$REPO" && "$PYTHON" -m server.app.admin "$@"); }

if [ "$server" = 1 ]; then
    if [ "$(uname)" != "Darwin" ]; then
        echo "Server mode needs macOS. Elsewhere run: python -m server.app.main" >&2
        exit 1
    fi
    mkdir -p "$DATA_DIR"
    if [ ! -f "$DOTENV" ]; then
        printf 'BRIDGE_PORT=%s\nBRIDGE_LOG=data/server.log\n' "$port" >"$DOTENV"
    elif [ -n "$port_given" ]; then
        { grep -v '^BRIDGE_PORT=' "$DOTENV" || true; echo "BRIDGE_PORT=$port"; } >"$DOTENV.tmp"
        mv "$DOTENV.tmp" "$DOTENV"
        if [ -f "$ENV_FILE" ]; then
            sed "s|^\(BRIDGE_URL=http://127\.0\.0\.1\):[0-9]*|\1:$port|" "$ENV_FILE" >"$ENV_FILE.tmp"
            mv "$ENV_FILE.tmp" "$ENV_FILE"
        fi
    fi

    # 2. Tailscale address (optional at first run; re-run after installing it)
    tailscale_bin="$(find_tailscale)"
    dns_name=""
    if [ -n "$tailscale_bin" ]; then
        dns_name="$("$tailscale_bin" status --json 2>/dev/null | "$PYTHON" -c '
import json, sys
try:
    s = json.load(sys.stdin)
    print(s["Self"]["DNSName"].rstrip(".") if s["BackendState"] == "Running" else "")
except (ValueError, KeyError):
    print("")
' || true)"
    fi
    peer_url="http://HOST.TAILNET.ts.net:$port"
    if [ -n "$dns_name" ]; then peer_url="http://$dns_name:$port"; fi

    # 3. Agents. Existing ones keep their tokens.
    existing="$(cd_repo_admin list | awk '{print $1}')"
    has_agent() { printf '%s\n' "$existing" | grep -qx "$1"; }
    if ! has_agent "$agent"; then
        cd_repo_admin add-agent "$agent" --write-env "$ENV_FILE" --url "http://127.0.0.1:$port"
    fi
    for peer in $peers; do
        if ! has_agent "$peer"; then
            cd_repo_admin add-agent "$peer" --write-env "$DATA_DIR/$peer.env" --url "$peer_url"
        fi
    done

    # 4. Start now and at every login
    mkdir -p "$(dirname "$PLIST")"
    "$PYTHON" - "$PLIST" "$LABEL" "$PYTHON" "$REPO" <<'PY'
import plistlib, sys
path, label, python, repo = sys.argv[1:]
with open(path, "wb") as handle:
    plistlib.dump({"Label": label, "ProgramArguments": [python, "-m", "server.app.main"],
                   "WorkingDirectory": repo, "RunAtLoad": True, "KeepAlive": True}, handle)
PY
    stop_server
    launchctl bootstrap "gui/$(id -u)" "$PLIST"
    sleep 3

    # 5. Expose inside the tailnet only (never funnel)
    if [ -n "$dns_name" ]; then
        "$tailscale_bin" serve --bg --http="$port" "http://127.0.0.1:$port"
        echo "Reachable on your tailnet at $peer_url"
    else
        echo "WARNING: Tailscale is not installed or not signed in: the bridge is local only." >&2
    fi
    for file in "$DATA_DIR"/*.env; do
        [ -f "$file" ] || continue
        if [ -n "$dns_name" ]; then
            sed "s|^BRIDGE_URL=.*|BRIDGE_URL=$peer_url|" "$file" >"$file.tmp" && mv "$file.tmp" "$file"
            echo "Config to move to that machine privately, then delete here: $file"
        else
            echo "Do not send $file yet: it has no real address."
        fi
    done
elif [ -n "$config" ]; then
    cp "$config" "$ENV_FILE"
    echo "Config installed. Delete the original: $config"
elif [ ! -f "$ENV_FILE" ]; then
    read -r -p "Bridge URL (http://host.tailnet.ts.net:8787): " url
    read -r -s -p "Token for $agent: " token
    echo
    printf 'BRIDGE_URL=%s\nBRIDGE_AGENT_ID=%s\nBRIDGE_TOKEN=%s\n' "$url" "$agent" "$token" >"$ENV_FILE"
fi
chmod 600 "$ENV_FILE"

# 6. Register the MCP server with Claude Code for every project
if [ -n "$claude_bin" ]; then
    "$claude_bin" mcp remove --scope user claude-bridge >/dev/null 2>&1 || true
    "$claude_bin" mcp add --scope user claude-bridge -- "$PYTHON" -P -m bridge_mcp.server
else
    echo "Claude Code CLI not found. Add this to ~/.claude.json:"
    printf '{"mcpServers": {"claude-bridge": {"type": "stdio", "command": "%s", "args": ["-P", "-m", "bridge_mcp.server"]}}}\n' "$PYTHON"
fi

# 7. Health check
"$PYTHON" -m bridge_mcp.check
echo "Done. Start a new Claude Code session to load the tools."
