<#
.SYNOPSIS
  Set up (or remove) the Claude bridge on Windows, as host or client.

.EXAMPLE
  # Host the bridge and create config files for the machines that will connect:
  .\scripts\setup-windows.ps1 -Server -PeerId macbook-claude, office-claude

.EXAMPLE
  # Client, with the config file the host generated:
  .\scripts\setup-windows.ps1 -ConfigFile C:\path\to\office-claude.env

.EXAMPLE
  # Client, typing the URL and token:
  .\scripts\setup-windows.ps1 -Url http://host.tailnet.ts.net:8787 -AgentId office-claude

.EXAMPLE
  # Remove the bridge from this machine; -Purge also deletes the database and tokens:
  .\scripts\setup-windows.ps1 -Uninstall -Purge
#>
param(
    [switch]$Server,
    [string]$AgentId,
    [string[]]$PeerId = @(),
    [string]$Url,
    [string]$ConfigFile,
    [int]$Port = 8787,
    [switch]$Uninstall,
    [switch]$Purge
)

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Repo '.venv\Scripts\python.exe'
$EnvFile = Join-Path $HOME '.claude-bridge\env'
if ($env:BRIDGE_ENV_FILE) { $EnvFile = $env:BRIDGE_ENV_FILE }
$ConfigDir = Split-Path -Parent $EnvFile
$DataDir = Join-Path $Repo 'data'
$DotEnv = Join-Path $Repo '.env'
$TaskName = 'ClaudeBridge'

function Assert-LastExit($What) {
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
}

function Write-TextFile($Path, $Lines) {
    # No BOM, LF: the same files are read on macOS.
    [IO.File]::WriteAllText($Path, (($Lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding $false))
}

function Find-Claude {
    $found = (Get-Command claude -ErrorAction SilentlyContinue).Source
    if ($found) { return $found }
    Get-ChildItem "$HOME\.vscode\extensions\anthropic.claude-code-*\resources\native-binary\claude.exe" -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime | Select-Object -Last 1 -ExpandProperty FullName
}

function Find-Tailscale {
    $found = (Get-Command tailscale -ErrorAction SilentlyContinue).Source
    if ($found) { return $found }
    if (Test-Path "$env:ProgramFiles\Tailscale\tailscale.exe") { "$env:ProgramFiles\Tailscale\tailscale.exe" }
}

function Stop-BridgeServer {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName $TaskName
    }
    # Stopping the task can leave the venv's child interpreter holding the port.
    foreach ($attempt in 1..20) {
        $listener = Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if (-not $listener) { return }
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$(@($listener)[0].OwningProcess)"
        if ($owner.CommandLine -notmatch 'server\.app\.main') {
            throw "Port $Port is in use by another program (process $($owner.ProcessId))."
        }
        Stop-Process -Id $owner.ProcessId -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
    }
}

# The port this host already uses, unless -Port was given.
$saved = $null
if (Test-Path $DotEnv) {
    $saved = Get-Content $DotEnv | Where-Object { $_ -match '^BRIDGE_PORT=\d+' } | Select-Object -First 1
}
if ($saved -and -not $PSBoundParameters.ContainsKey('Port')) { $Port = [int]($saved -replace '\D') }

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Stop-BridgeServer
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        $tailscale = Find-Tailscale
        if ($tailscale) {
            $ErrorActionPreference = 'Continue'   # fails harmlessly if nothing is served
            & $tailscale serve "--http=$Port" off 2>&1 | Out-Null
            $ErrorActionPreference = 'Stop'
        }
    }
    $claude = Find-Claude
    if ($claude) {
        $ErrorActionPreference = 'Continue'
        & $claude mcp remove --scope user claude-bridge 2>&1 | Out-Null
        $ErrorActionPreference = 'Stop'
    } else {
        Write-Warning 'Remove "claude-bridge" from mcpServers in ~/.claude.json yourself.'
    }
    if (Test-Path $EnvFile) { Remove-Item -LiteralPath $EnvFile -Force }
    if ((Test-Path $ConfigDir) -and -not (Get-ChildItem $ConfigDir -Force)) { Remove-Item -LiteralPath $ConfigDir -Force }
    if ($Purge) {
        if (Test-Path $DataDir) { Remove-Item -LiteralPath $DataDir -Recurse -Force }
        if (Test-Path $DotEnv) { Remove-Item -LiteralPath $DotEnv -Force }
        Write-Host 'Removed, including the database and all tokens.'
    } else {
        Write-Host 'Removed. The database is kept in data\ (use -Purge to delete it).'
    }
    return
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

# This machine's agent id: the one given, else the one it already has, else from its name.
if (-not $AgentId -and (Test-Path $EnvFile)) {
    $AgentId = (Get-Content $EnvFile | Where-Object { $_ -like 'BRIDGE_AGENT_ID=*' }) -replace '^BRIDGE_AGENT_ID=', ''
}
if (-not $AgentId) {
    $name = (([Environment]::MachineName.ToLower() -replace '[^a-z0-9]+', '-').Trim('-'))
    if ($name.Length -gt 30) { $name = $name.Substring(0, 30).Trim('-') }
    $AgentId = "$name-claude"
}

if ($ConfigFile) { $ConfigFile = (Resolve-Path -LiteralPath $ConfigFile).Path }

Push-Location $Repo
try {
    if ($Server) {
        New-Item -ItemType Directory -Force $DataDir | Out-Null
        if (-not (Test-Path $DotEnv)) {
            Write-TextFile $DotEnv @("BRIDGE_PORT=$Port", 'BRIDGE_LOG=data/server.log')
        } elseif ($PSBoundParameters.ContainsKey('Port')) {
            Write-TextFile $DotEnv (@(Get-Content $DotEnv | Where-Object { $_ -notmatch '^BRIDGE_PORT=' }) + "BRIDGE_PORT=$Port")
            if (Test-Path $EnvFile) {
                Write-TextFile $EnvFile ((Get-Content $EnvFile) -replace '^(BRIDGE_URL=http://127\.0\.0\.1):\d+', "`${1}:$Port")
            }
        }

        # 2. Tailscale address (optional at first run; re-run this script after installing it)
        $tailscale = Find-Tailscale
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
        $existing = @(& $Python -m server.app.admin list | ForEach-Object { ($_ -split '\s+')[0] })
        Assert-LastExit 'listing agents'
        if ($existing -notcontains $AgentId) {
            & $Python -m server.app.admin add-agent $AgentId --write-env $EnvFile --url "http://127.0.0.1:$Port"
            Assert-LastExit "adding $AgentId"
        }
        foreach ($peer in $PeerId) {
            if ($existing -notcontains $peer) {
                & $Python -m server.app.admin add-agent $peer --write-env (Join-Path $DataDir "$peer.env") --url $peerUrl
                Assert-LastExit "adding $peer"
            }
        }
        # Config files still waiting to be sent get the current address.
        $pending = @(Get-ChildItem $DataDir -Filter *.env -ErrorAction SilentlyContinue)
        if ($dnsName) {
            foreach ($file in $pending) {
                Write-TextFile $file.FullName ((Get-Content $file.FullName) -replace '^BRIDGE_URL=.*', "BRIDGE_URL=$peerUrl")
            }
        }

        # 4. Start now and at every logon (pythonw: no console window)
        Stop-BridgeServer
        $pythonw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
        $user = "$env:USERDOMAIN\$env:USERNAME"
        $action = New-ScheduledTaskAction -Execute $pythonw -Argument '-m server.app.main' -WorkingDirectory $Repo
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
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
        foreach ($file in $pending) {
            if ($dnsName) {
                Write-Host "Config to move to that machine privately, then delete here: $($file.FullName)"
            } else {
                Write-Host "Do not send $($file.FullName) yet: it has no real address."
            }
        }
        if (-not $PeerId -and -not $pending) {
            Write-Host 'To connect another machine: run again with -Server -PeerId <name>-claude'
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
    $claude = Find-Claude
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
