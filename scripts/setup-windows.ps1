<#
.SYNOPSIS
  Set up the Claude bridge on Windows.

.EXAMPLE
  # On the machine that hosts the bridge (creates agents, starts the server):
  .\scripts\setup-windows.ps1 -Server

.EXAMPLE
  # On a client, with the config file the host generated:
  .\scripts\setup-windows.ps1 -ConfigFile C:\path\to\windows-claude.env

.EXAMPLE
  # On a client, typing the URL and token:
  .\scripts\setup-windows.ps1 -Url http://host.tailnet.ts.net:8787 -AgentId windows-claude
#>
param(
    [switch]$Server,
    [string]$AgentId = 'windows-claude',
    [string]$PeerId = 'mac-claude',
    [string]$Url,
    [string]$ConfigFile,
    [int]$Port = 8787
)

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo '.venv\Scripts\python.exe'
$ConfigDir = Join-Path $HOME '.claude-bridge'
$EnvFile = Join-Path $ConfigDir 'env'
$TaskName = 'ClaudeBridge'

function Assert-LastExit($What) {
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
}

function Write-TextFile($Path, $Lines) {
    # No BOM, LF: the same files are read on macOS.
    [IO.File]::WriteAllText($Path, (($Lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))
}

# 1. Virtual environment and package
if (-not (Test-Path $Python)) {
    $found = $false
    foreach ($version in '3.13', '3.12', '3.14') {
        if (Get-Command py -ErrorAction SilentlyContinue) {
            $ErrorActionPreference = 'Continue'   # 5.1 throws on redirected native stderr
            & py "-$version" -c "pass" 2>$null
            $ErrorActionPreference = 'Stop'
            if ($LASTEXITCODE -eq 0) {
                & py "-$version" -m venv (Join-Path $Repo '.venv'); Assert-LastExit 'venv'
                $found = $true; break
            }
        }
    }
    if (-not $found) {
        & python -c "import sys; sys.exit(sys.version_info < (3, 12))"; Assert-LastExit 'Python 3.12+ check'
        & python -m venv (Join-Path $Repo '.venv'); Assert-LastExit 'venv'
    }
}
Write-Host 'Installing dependencies...'
& $Python -m pip install --quiet --disable-pip-version-check -e $Repo; Assert-LastExit 'pip install'
New-Item -ItemType Directory -Force $ConfigDir | Out-Null

if ($ConfigFile) { $ConfigFile = (Resolve-Path -LiteralPath $ConfigFile).Path }

Push-Location $Repo
try {
    if ($Server) {
        $dataDir = Join-Path $Repo 'data'
        New-Item -ItemType Directory -Force $dataDir | Out-Null
        $dotenv = Join-Path $Repo '.env'
        if (-not (Test-Path $dotenv)) {
            Write-TextFile $dotenv @("BRIDGE_PORT=$Port", 'BRIDGE_LOG=data/server.log')
        } else {
            $current = Get-Content $dotenv | Where-Object { $_ -match '^BRIDGE_PORT=(\d+)' } | Select-Object -First 1
            if (-not $PSBoundParameters.ContainsKey('Port')) {
                if ($current) { $Port = [int]($current -replace '\D') }
            } else {
                Write-TextFile $dotenv (@(Get-Content $dotenv | Where-Object { $_ -notmatch '^BRIDGE_PORT=' }) + "BRIDGE_PORT=$Port")
                if (Test-Path $EnvFile) {
                    Write-TextFile $EnvFile ((Get-Content $EnvFile) -replace '^(BRIDGE_URL=http://127\.0\.0\.1):\d+', "`${1}:$Port")
                }
            }
        }

        # 2. Tailscale address (optional at first run; re-run this script after installing it)
        $tailscale = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
        if (-not $tailscale -and (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe")) {
            $tailscale = "$env:ProgramFiles\Tailscale\tailscale.exe"
        }
        $dnsName = $null
        if ($tailscale) {
            $ErrorActionPreference = 'Continue'
            $status = & $tailscale status --json 2>$null | Out-String
            $ErrorActionPreference = 'Stop'
            if ($LASTEXITCODE -eq 0) {
                $parsed = $status | ConvertFrom-Json
                if ($parsed.BackendState -eq 'Running') { $dnsName = $parsed.Self.DNSName.TrimEnd('.') }
            }
        }
        $peerUrl = "http://HOST.TAILNET.ts.net:$Port"
        if ($dnsName) { $peerUrl = "http://${dnsName}:$Port" }

        # 3. Agents. Existing ones keep their tokens.
        $existing = & $Python -m server.app.admin list | ForEach-Object { ($_ -split '\s+')[0] }
        Assert-LastExit 'listing agents'
        if ($existing -notcontains $AgentId) {
            & $Python -m server.app.admin add-agent $AgentId --write-env $EnvFile --url "http://127.0.0.1:$Port"
            Assert-LastExit "adding $AgentId"
        }
        $peerFile = Join-Path $dataDir "$PeerId.env"
        if ($existing -notcontains $PeerId) {
            & $Python -m server.app.admin add-agent $PeerId --write-env $peerFile --url $peerUrl
            Assert-LastExit "adding $PeerId"
        } elseif ($dnsName -and (Test-Path $peerFile)) {
            Write-TextFile $peerFile ((Get-Content $peerFile) -replace '^BRIDGE_URL=.*', "BRIDGE_URL=$peerUrl")
        }

        # 4. Start now and at every logon (pythonw: no console window)
        $pythonw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
        $user = "$env:USERDOMAIN\$env:USERNAME"
        $action = New-ScheduledTaskAction -Execute $pythonw -Argument '-m server.app.main' -WorkingDirectory $Repo
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        $running = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($running) { Stop-ScheduledTask -TaskName $TaskName }
        # Stopping the task can leave the venv's child interpreter holding the port.
        foreach ($attempt in 1..20) {
            $listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
            if (-not $listener) { break }
            $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener[0].OwningProcess)"
            if ($owner.CommandLine -notmatch 'server\.app\.main') {
                throw "Port $Port is in use by another program (process $($owner.ProcessId))."
            }
            Stop-Process -Id $owner.ProcessId -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 500
        }
        Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings `
            -Description 'Claude-to-Claude bridge server' -Force | Out-Null
        Start-ScheduledTask -TaskName $TaskName
        Start-Sleep -Seconds 3

        # 5. Expose inside the tailnet only (never funnel)
        if ($dnsName) {
            & $tailscale serve --bg "--http=$Port" "http://127.0.0.1:$Port"
            Assert-LastExit 'tailscale serve'
            Write-Host "Reachable on your tailnet at $peerUrl"
        } else {
            Write-Warning 'Tailscale is not installed or not signed in: the bridge is local only. Sign in, then run this again.'
        }
        if ((Test-Path $peerFile) -and -not $dnsName) {
            Write-Host "Do not send $peerFile yet: it has no real address. Run this again once Tailscale is up."
        } elseif (Test-Path $peerFile) {
            Write-Host "Config for ${PeerId}: $peerFile"
            Write-Host 'Move it to that machine privately (Taildrop or a password manager), then delete it here.'
        }
    }
    elseif ($ConfigFile) {
        Copy-Item -LiteralPath $ConfigFile -Destination $EnvFile -Force
        Write-Host "Config installed. Delete the original: $ConfigFile"
    }
    elseif ($Url) {
        $secure = Read-Host "Token for $AgentId" -AsSecureString
        $token = (New-Object Net.NetworkCredential('', $secure)).Password
        Write-TextFile $EnvFile @("BRIDGE_URL=$Url", "BRIDGE_AGENT_ID=$AgentId", "BRIDGE_TOKEN=$token")
    }
    elseif (-not (Test-Path $EnvFile)) {
        throw 'Give -Server, -ConfigFile or -Url (see Get-Help on this script).'
    }

    # 6. Register the MCP server with Claude Code for every project
    $claude = (Get-Command claude -ErrorAction SilentlyContinue).Source
    if (-not $claude) {
        $claude = Get-ChildItem "$HOME\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe" -ErrorAction SilentlyContinue |
            Sort-Object LastWriteTime | Select-Object -Last 1 -ExpandProperty FullName
    }
    if ($claude) {
        $ErrorActionPreference = 'Continue'   # "remove" fails harmlessly on a first run
        & $claude mcp remove --scope user claude-bridge 2>&1 | Out-Null
        $ErrorActionPreference = 'Stop'
        & $claude mcp add --scope user claude-bridge '--' $Python -P -m bridge_mcp.server
        Assert-LastExit 'claude mcp add'
    } else {
        Write-Warning 'Claude Code CLI not found. Add this under "mcpServers" in ~/.claude.json:'
        @{ 'claude-bridge' = @{ type = 'stdio'; command = $Python; args = @('-P', '-m', 'bridge_mcp.server') } } |
            ConvertTo-Json -Depth 4 | Write-Host
    }

    # 7. Health check
    & $Python -m bridge_mcp.check; Assert-LastExit 'health check'
    Write-Host 'Done. Start a new Claude Code session to load the tools.'
}
finally {
    Pop-Location
}
