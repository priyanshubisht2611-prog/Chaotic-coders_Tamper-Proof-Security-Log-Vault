<#
.SYNOPSIS
  Start the whole Sentinel Vault demo stack on Windows PowerShell; Ctrl+C stops all of it.

.DESCRIPTION
  PowerShell version of scripts/dev.sh (run scripts/setup.sh once first, from Git Bash).
  Starts a Hardhat node (reused if one already answers on port 8545), deploys LogVault
  if needed, then log_generator.py, hash_windows.py (seals and anchors), the API in demo
  mode and the Vite dev server (bound to 127.0.0.1). Output goes to data\logs\<service>.log.

  Demo settings, unless already set in your session: SENTINEL_WINDOW_SECONDS=30,
  SENTINEL_DATA_DIR=<repo>\data\dev, SENTINEL_API_KEYS_FILE=<repo>\data\api_keys.json.
  SENTINEL_DEMO_MODE is always 1. Your session's variables are restored on exit.

  When a NEW Hardhat node is started, the previous data\dev folder is moved to
  data\dev-previous\<timestamp>\ (its anchors were on the old, in-memory chain).

.PARAMETER StopAfterSeconds
  Stop everything after this many seconds instead of waiting for Ctrl+C (for smoke tests).

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\dev.ps1
#>
param([int]$StopAfterSeconds = 0)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $Py)) { throw 'backend\.venv not found. Run scripts/setup.sh first (in Git Bash).' }
foreach ($dir in 'blockchain\node_modules', 'frontend\node_modules') {
    if (-not (Test-Path (Join-Path $Root $dir))) { throw "$dir not found. Run scripts/setup.sh first." }
}

# ---- environment (restored in the finally block) ----------------------------------------
$saved = @{}
function Set-DemoEnv([string]$Name, [string]$Value, [switch]$KeepExisting) {
    $current = [Environment]::GetEnvironmentVariable($Name, 'Process')
    $saved[$Name] = $current
    if ($KeepExisting -and $current) { return }
    [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
}

$DefaultDataDir = Join-Path $Root 'data\dev'
$LogDir = Join-Path $Root 'data\logs'
$RpcUrl = if ($env:SENTINEL_RPC_URL) { $env:SENTINEL_RPC_URL } else { 'http://127.0.0.1:8545' }
$ApiUrl = 'http://127.0.0.1:' + $(if ($env:SENTINEL_PORT) { $env:SENTINEL_PORT } else { '5000' })
$services = @()

function Test-Url([string]$Url, [switch]$Rpc) {
    try {
        if ($Rpc) {
            $body = '{"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}'
            Invoke-RestMethod -Uri $Url -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 2 | Out-Null
        } else {
            Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2 | Out-Null
        }
        return $true
    } catch { return $false }
}

function Start-DevService([string]$Name, [string]$Dir, [string]$Command) {
    # cmd.exe runs npm/npx (.cmd files) and python alike; output goes to data\logs.
    # /s /c "<command>": cmd strips only the outer quotes, so quoted paths survive.
    $log = Join-Path $LogDir "$Name.log"
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList "/d /s /c `"$Command > `"$log`" 2>&1`"" `
        -WorkingDirectory $Dir -WindowStyle Hidden -PassThru
    $script:services += [pscustomobject]@{ Name = $Name; Process = $p }
    Write-Host "  started $Name (log: data\logs\$Name.log)"
    return $p
}

function Wait-DevService([string]$Name, [string]$Url, $Process, [switch]$Rpc) {
    $deadline = (Get-Date).AddSeconds(90)
    while ((Get-Date) -lt $deadline) {
        if (Test-Url $Url -Rpc:$Rpc) { Write-Host "  $Name is up: $Url"; return }
        if ($Process.HasExited) { throw "$Name exited during start-up; see its log in data\logs\." }
        Start-Sleep -Seconds 1
    }
    throw "$Name did not answer at $Url within 90 s; see its log in data\logs\."
}

try {
    Set-DemoEnv SENTINEL_WINDOW_SECONDS '30' -KeepExisting
    Set-DemoEnv SENTINEL_DATA_DIR $DefaultDataDir -KeepExisting
    Set-DemoEnv SENTINEL_API_KEYS_FILE (Join-Path $Root 'data\api_keys.json') -KeepExisting
    Set-DemoEnv SENTINEL_DEMO_MODE '1'
    Set-DemoEnv PYTHONUNBUFFERED '1'
    New-Item -ItemType Directory -Force $LogDir | Out-Null

    Write-Host 'Sentinel Vault dev stack'
    Write-Host "  data folder: $env:SENTINEL_DATA_DIR"
    Write-Host "  API keys:    $env:SENTINEL_API_KEYS_FILE"
    Write-Host "  windows:     $env:SENTINEL_WINDOW_SECONDS s"

    Write-Host "`n[1/6] Hardhat node"
    if (Test-Url $RpcUrl -Rpc) {
        Write-Host "  a node is already running at $RpcUrl; reusing it (this script will not stop it)"
    } else {
        $dataDir = $env:SENTINEL_DATA_DIR
        if ((Test-Path $dataDir) -and (Get-ChildItem -Force $dataDir | Select-Object -First 1)) {
            if ((Resolve-Path $dataDir).Path -eq $DefaultDataDir) {
                $old = Join-Path $Root ('data\dev-previous\' + (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ'))
                New-Item -ItemType Directory -Force (Split-Path $old) | Out-Null
                Move-Item $dataDir $old
                Write-Host "  new chain: the previous demo data was moved to $old"
            } else {
                Write-Host "  WARNING: new chain, but $dataDir already holds a vault; its earlier anchors are not on this chain."
            }
        }
        $node = Start-DevService 'hardhat-node' (Join-Path $Root 'blockchain') 'npx hardhat node'
        Wait-DevService 'Hardhat node' $RpcUrl $node -Rpc
    }
    New-Item -ItemType Directory -Force $env:SENTINEL_DATA_DIR | Out-Null

    Write-Host "`n[2/6] LogVault contract"
    # cmd.exe runs the Python steps so their stderr never becomes a PowerShell error.
    $check = "`"$Py`" -c `"import sys, chain_client; sys.exit(0 if chain_client.get_client()[0] else 1)`""
    $p = Start-Process -FilePath 'cmd.exe' -ArgumentList "/d /s /c `"$check >nul 2>&1`"" `
        -WorkingDirectory (Join-Path $Root 'backend') -NoNewWindow -Wait -PassThru
    if ($p.ExitCode -eq 0) {
        Write-Host "  the existing deployment works: $env:SENTINEL_DATA_DIR\deployment.json"
    } else {
        $deployLog = Join-Path $LogDir 'deploy.log'
        $p = Start-Process -FilePath 'cmd.exe' -ArgumentList "/d /s /c `"`"$Py`" blockchain\deploy.py > `"$deployLog`" 2>&1`"" `
            -WorkingDirectory $Root -NoNewWindow -Wait -PassThru
        Get-Content $deployLog | Write-Host
        if ($p.ExitCode -ne 0) { throw 'deploy failed; see data\logs\deploy.log' }
    }

    Write-Host "`n[3/6] log generator"
    Start-DevService 'log-generator' $Root "`"$Py`" backend\log_generator.py" | Out-Null
    Write-Host "[4/6] sealer and anchorer (hash_windows.py, one window every $env:SENTINEL_WINDOW_SECONDS s)"
    Start-DevService 'hash-windows' $Root "`"$Py`" backend\hash_windows.py" | Out-Null
    Write-Host '[5/6] API (demo mode)'
    $api = Start-DevService 'api' $Root "`"$Py`" backend\dashboard_app.py"
    Wait-DevService 'API' "$ApiUrl/api/health" $api

    Write-Host "`n[6/6] dashboard (Vite)"
    # --host 127.0.0.1 overrides `host: true` in vite.config.ts (no access from the network).
    $web = Start-DevService 'frontend' (Join-Path $Root 'frontend') 'npm run dev -- --host 127.0.0.1'
    Wait-DevService 'Dashboard' 'http://127.0.0.1:3000/' $web

    Write-Host "`nEverything is running. Press Ctrl+C to stop all services."
    Write-Host "  Dashboard  http://127.0.0.1:3000"
    Write-Host "  API        $ApiUrl/api/status"
    Write-Host "  Logs       data\logs\"
    Write-Host "The first window is sealed and anchored within $env:SENTINEL_WINDOW_SECONDS s; click 'Verify Logs' to refresh."
    if (-not (Test-Path $env:SENTINEL_API_KEYS_FILE)) {
        Write-Host "`nNo API keys yet, so only the public views work. In another terminal, create two admins:"
        Write-Host "  & `"$Py`" backend\manage_keys.py add alice admin"
        Write-Host "  & `"$Py`" backend\manage_keys.py add bob admin"
    }

    $started = Get-Date
    while ($true) {
        Start-Sleep -Seconds 2
        foreach ($s in $services) {
            if ($s.Process.HasExited) { throw "$($s.Name) stopped unexpectedly; see data\logs\$($s.Name).log" }
        }
        if ($StopAfterSeconds -gt 0 -and ((Get-Date) - $started).TotalSeconds -ge $StopAfterSeconds) { break }
    }
} finally {
    # Runs on Ctrl+C too. taskkill /T stops each service with its child processes.
    if ($services.Count -gt 0) {
        Write-Host "`nStopping services ..."
        foreach ($s in $services) {
            if (-not $s.Process.HasExited) { & taskkill.exe /F /T /PID $s.Process.Id 2>&1 | Out-Null }
        }
        Write-Host 'All services stopped. Logs are in data\logs\.'
    }
    foreach ($name in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($name, $saved[$name], 'Process')
    }
}
