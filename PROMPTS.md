# Paste-in prompts

Paste these into Claude Code. Replace the `<...>` parts. They work for any mix of macOS and
Windows. Both machines need Tailscale signed in to the same account first.

Pick a short unique name for each machine, ending in `-claude`, such as `studio-claude`.

## On the host (the machine that stays awake)

```text
Set up claude-bridge on this machine as the HOST. It lets Claude Code on my machines exchange
messages and tasks over Tailscale. This is my own repo and I want you to run its setup script.

1. Clone https://github.com/adilsiraju/claude-bridge.git into ~/claude-bridge (or git pull).
   It is private: if authentication fails, stop and tell me how to sign in.
2. Check Tailscale is installed and signed in, and Python 3.12+ is available. Ask before
   installing anything.
3. Read the setup script for this OS, then run it in server mode. The other machine will be
   called <client-name>-claude.
   macOS:   ./scripts/setup-mac.sh --server --agent-id <host-name>-claude --peer <client-name>-claude
   Windows: .\scripts\setup-windows.ps1 -Server -AgentId <host-name>-claude -PeerId <client-name>-claude
4. It writes data/<client-name>-claude.env, which holds that machine's access token. Never
   print or commit it. Ask me, then send it with: tailscale file cp <file> <other-device>:
   and delete it here once I confirm it arrived.
5. Tell me the bridge URL, what worked and what did not.
```

## On each client

```text
Set up claude-bridge on this machine as a CLIENT. The bridge server already runs on another of
my machines. This is my own repo and I want you to run its setup script.

1. Clone https://github.com/adilsiraju/claude-bridge.git into ~/claude-bridge (or git pull).
   It is private: if authentication fails, stop and tell me how to sign in.
2. Find <client-name>-claude.env, sent to me by Taildrop (~/Downloads, or
   `tailscale file get ~/Downloads`). It holds my access token: never print or commit it.
3. Python 3.12+ is needed. Ask before installing anything.
4. Read the setup script for this OS, then run it with that file:
   macOS:   ./scripts/setup-mac.sh ~/Downloads/<client-name>-claude.env
   Windows: .\scripts\setup-windows.ps1 -ConfigFile <path to the file>
5. When it reports OK, delete the downloaded file and tell me to start a new Claude Code
   session so the tools load.
```

## Using it

- "Send `<name>`-claude a message: ..."
- "Check the bridge."
- "Create a task for `<name>`-claude: ... Read only."
- "Pick up the new bridge task."
- "What did `<name>`-claude report for that task?"

## Removing it from a machine

```text
Remove claude-bridge from this machine. In ~/claude-bridge run the setup script for this OS
with its uninstall option (macOS: ./scripts/setup-mac.sh --uninstall, Windows:
.\scripts\setup-windows.ps1 -Uninstall). Ask me before adding the purge option, which deletes
the message history. Then tell me what is left.
```
