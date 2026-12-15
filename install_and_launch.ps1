<#
.SYNOPSIS
    Install, start, stop and inspect LexResearch AI on Windows from one command.

.DESCRIPTION
    The first run creates .venv, installs the pinned Python dependencies, copies .env from
    .env.example only when .env is absent, creates or migrates the SQLite schema, and builds the
    React client. Later runs reuse all of it: dependency installation is keyed to a hash of
    requirements.txt/pyproject.toml, and the frontend build is keyed to a hash of its sources.
    Neither is repeated when nothing changed.

    The server is started as one detached process serving the API and the built client on the same
    localhost port, so there is no second terminal to babysit. Its pid, port and log paths are
    recorded in .run\server.json. Stop it with -Stop; restart it with -Restart.

    Before any pending schema migration is applied, a verified backup is taken with SQLite's online
    backup API. A failed backup stops the launch rather than migrating an unprotected database.
    Your .env, database, uploads, exports and manuscripts are never overwritten by this script.

    Paid APIs stay off, no chargeable request is made, and this script neither submits research nor
    contacts a journal.

.PARAMETER Stop
    Stop the server recorded in .run\server.json and wait for the port to be released.

.PARAMETER Restart
    Stop a running server, then perform the normal start.

.PARAMETER Status
    Show whether the server is running, its pid, port, URL and health. Changes nothing.

.PARAMETER Diagnose
    Print the operations diagnostic (backend, database, schema, model, providers, runs, approvals,
    spend, scheduler, storage, backups), the server state and the tail of its error log. Changes
    nothing.

.PARAMETER Backup
    Create and verify an online backup, then exit. Does not start the application.

.PARAMETER Update
    Stop a running server, force the dependency check and frontend rebuild, back up before any
    pending migration, then start. Replace the application files first; this script does not fetch
    source code or touch your data.

.PARAMETER Offline
    Start with LRP_OFFLINE_MODE=true. No provider is contacted; the local model may still be used.

.PARAMETER SkipInstall
    Do not run pip at all, even if the dependency hash changed.

.PARAMETER SkipWeb
    Start the API only. The built client is not required or served.

.PARAMETER Dashboard
    Start the legacy Streamlit dashboard on http://localhost:8501 instead of the React workbench.

.PARAMETER NoBrowser
    Do not open a browser after a successful start.

.PARAMETER Test
    Run the test suite once during this launch. Test failures are reported but do not silently
    count as a pass.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1
    First run installs and starts; later runs start in seconds.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Stop
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Restart
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Diagnose
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Backup
    powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Update

.NOTES
    Local-only by default: the API binds 127.0.0.1. Opening it to the network requires an API key
    and is deliberately not a switch on this script. If the port is held by another program, pass
    -Port with a free one.
#>
[CmdletBinding()]
param(
    [switch]$Test,
    [switch]$Offline,
    [switch]$SkipInstall,
    [switch]$SkipWeb,
    [switch]$Dashboard,
    [switch]$NoBrowser,
    [switch]$Stop,
    [switch]$Restart,
    [switch]$Status,
    [switch]$Diagnose,
    [switch]$Backup,
    [switch]$Update,
    [switch]$ForceInstall,
    [switch]$ForceBuild,
    [int]$Port = 8030,
    [string]$PythonExe
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
$RunDir = Join-Path $Root '.run'
$StateFile = Join-Path $RunDir 'server.json'
$VenvPython = Join-Path $Root '.venv\Scripts\python.exe'
$Frontend = Join-Path $Root 'frontend'
$env:PYTHONPATH = Join-Path $Root 'src'

function Write-Step([string]$Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}
function Write-Note([string]$Message) { Write-Host "    $Message" -ForegroundColor DarkGray }
function Write-Warn([string]$Message) { Write-Host "    $Message" -ForegroundColor Yellow }
function Fail([string]$Message) {
    Write-Host ""
    Write-Host "STOPPED: $Message" -ForegroundColor Red
    exit 1
}
function Get-Sha256([string]$TextValue) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($TextValue)))).Replace('-', '').ToLowerInvariant()
    } finally { $sha.Dispose() }
}
function Get-FileSha([string]$Path) {
    return (Get-FileHash -Path $Path -Algorithm SHA256 -ErrorAction Stop).Hash.ToLowerInvariant()
}
function Test-Port([int]$Number) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $client.Connect('127.0.0.1', $Number)
        return $true
    } catch { return $false } finally { $client.Dispose() }
}
function Test-ApiHealth([int]$Number) {
    try {
        $response = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$Number/api/v1/health" -TimeoutSec 2
        return ($response.StatusCode -eq 200)
    } catch { return $false }
}
function Read-State {
    if (-not (Test-Path $StateFile)) { return $null }
    try { return (Get-Content $StateFile -Raw | ConvertFrom-Json) } catch { return $null }
}
function Get-OwnedProcess($State) {
    if (-not $State -or -not $State.pid) { return $null }
    try { $process = Get-Process -Id ([int]$State.pid) -ErrorAction Stop } catch { return $null }
    if ($process.ProcessName -notmatch 'python') { return $null }
    try {
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$($process.Id)" -ErrorAction Stop
        if ($info.CommandLine -and $info.CommandLine -notmatch 'legalresearch|streamlit') { return $null }
    } catch { }
    return $process
}
function Wait-Api([int]$Number, [int]$Seconds, $Process) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-ApiHealth $Number) { return $true }
        if ($Process -and $Process.HasExited) { return $false }
        Start-Sleep -Milliseconds 500
    }
    return (Test-ApiHealth $Number)
}
function Wait-Tcp([int]$Number, [int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Port $Number) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return $false
}
function Show-LogTail([string]$Path, [int]$Lines = 20) {
    if (-not $Path -or -not (Test-Path $Path)) { return }
    Write-Host "    last $Lines lines of $Path" -ForegroundColor DarkGray
    Get-Content $Path -Tail $Lines | ForEach-Object { Write-Host "      $_" -ForegroundColor DarkGray }
}

function Show-Status {
    $state = Read-State
    if (-not $state) {
        Write-Host "not running (no .run\server.json)"
        if (Test-Port $Port) { Write-Warn "port $Port is held by another process; this script did not start it" }
        return
    }
    $process = Get-OwnedProcess $state
    $running = $null -ne $process
    $health = $false
    if ($running) {
        if ($state.mode -eq 'dashboard') { $health = Test-Port ([int]$state.port) }
        else { $health = Test-ApiHealth ([int]$state.port) }
    }
    Write-Host ""
    Write-Host "lexresearch: $(if ($running) { 'running' } else { 'stopped' })" -ForegroundColor $(if ($running) { 'Green' } else { 'DarkGray' })
    Write-Host "    pid        $($state.pid)"
    Write-Host "    mode       $($state.mode)"
    Write-Host "    url        $($state.url)"
    Write-Host "    started    $($state.started_at)"
    Write-Host "    health     $(if ($health) { 'answering' } else { if ($running) { 'not ready yet' } else { 'not running' } })"
    Write-Host "    stdout     $($state.log_out)"
    Write-Host "    stderr     $($state.log_err)"
    if ($running -and -not $health -and $state.log_err) { Show-LogTail $state.log_err 15 }
}

function Stop-Server {
    $state = Read-State
    if (-not $state) {
        Write-Host "nothing recorded as running; no process was stopped"
        return
    }
    $process = Get-OwnedProcess $state
    if (-not $process) {
        Write-Warn "pid $($state.pid) is gone or is no longer this application; clearing stale state"
        Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
        return
    }
    Write-Step "Stopping lexresearch (pid $($process.Id))"
    # Ask politely first: taskkill without /F posts a close request. The API is a console process,
    # so wait for the port rather than assuming the request was handled. taskkill can fail on a
    # console child that has no window; that is not fatal and must not abort the stop.
    $savedPreference = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & taskkill /PID $process.Id /T 2>&1 | Out-Null } catch { }
    $deadline = (Get-Date).AddSeconds(12)
    while ((Get-Date) -lt $deadline -and -not $process.HasExited) { Start-Sleep -Milliseconds 400 }
    if (-not $process.HasExited) {
        Write-Warn "process did not exit in 12s; terminating it. SQLite WAL makes an abrupt stop recoverable"
        try { & taskkill /PID $process.Id /T /F 2>&1 | Out-Null } catch { }
        Start-Sleep -Milliseconds 800
        if (-not $process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 800
    }
    $ErrorActionPreference = $savedPreference
    $port = [int]$state.port
    $waited = 0
    while ((Test-Port $port) -and $waited -lt 20) { Start-Sleep -Milliseconds 250; $waited++ }
    Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
    if (Test-Port $port) { Write-Warn "port $port is still held; check for another process before restarting" }
    else { Write-Host "stopped" -ForegroundColor Green }
}

# ------------------------------------------------------------------ no-Python commands first
if ($Status) { Show-Status; exit 0 }
if ($Stop -and -not $Restart) { Stop-Server; exit 0 }
if ($Update -or $Restart) {
    $existing = Get-OwnedProcess (Read-State)
    if ($existing) { Stop-Server }
}
if ($Update) { $ForceInstall = $true; $ForceBuild = $true }

# ---------------------------------------------------------------------- locate a real Python
function Find-Python([string]$Preferred) {
    $candidates = @()
    if ($Preferred) { $candidates += ,@($Preferred, @()) }
    $candidates += ,@('py', @('-3.11'))
    $candidates += ,@('py', @())
    $candidates += ,@('python', @())
    foreach ($entry in $candidates) {
        $exe = $entry[0]
        $exeArgs = $entry[1]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
        try { $version = & $exe @exeArgs -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null } catch { continue }
        if ($LASTEXITCODE -ne 0 -or -not $version) { continue }
        $major, $minor = $version.Split('.')
        if ([int]$major -eq 3 -and [int]$minor -ge 10) {
            return @{ Exe = $exe; Args = $exeArgs; Version = $version }
        }
        Write-Note "skipped $exe $($exeArgs -join ' '): Python $version (3.10 or newer needed)"
    }
    return $null
}

Write-Step "Checking Python"
$found = Find-Python $PythonExe
if (-not $found) {
    Fail "No usable Python 3.10+ was found. Install Python 3.11 from python.org, tick 'Add python.exe to PATH', and run again."
}
Write-Note "using $($found.Exe) $($found.Args -join ' ') -> Python $($found.Version)"

if (-not (Test-Path $VenvPython)) {
    Write-Step "Creating the virtual environment (.venv)"
    & $found.Exe @($found.Args + @('-m', 'venv', '.venv'))
    if ($LASTEXITCODE -ne 0) { Fail "python -m venv .venv failed" }
} else {
    Write-Note "reusing .venv (the interpreter is not recreated on every launch)"
}

# ----------------------------------------------------------------------- .env, never overwritten
$EnvFile = Join-Path $Root '.env'
if (-not (Test-Path $EnvFile)) {
    if (-not (Test-Path (Join-Path $Root '.env.example'))) { Fail ".env.example is missing; cannot create .env" }
    Write-Step "Creating .env from .env.example (paid APIs stay off)"
    Copy-Item (Join-Path $Root '.env.example') $EnvFile
    Write-Note "edit .env only to add a free API key or change a path; this script never overwrites it"
} else {
    Write-Note ".env kept as it is"
}
if ($Offline) {
    $env:LRP_OFFLINE_MODE = 'true'
    Write-Note "offline mode forced for this and any process it starts"
}

# ----------------------------------------------------------- dependency install, hash-keyed
$depsSeed = $found.Version
foreach ($name in @('requirements.txt', 'pyproject.toml', 'setup.cfg', 'setup.py')) {
    $path = Join-Path $Root $name
    if (Test-Path $path) { $depsSeed += "|$name=$((Get-FileSha $path))" }
}
$depsHash = Get-Sha256 $depsSeed
$depsStamp = Join-Path $Root '.venv\.lrp-deps-hash'
$recorded = ''
if (Test-Path $depsStamp) { $recorded = (Get-Content $depsStamp -Raw).Trim() }
$importsOk = $false
if (Test-Path $VenvPython) {
    & $VenvPython -c "import legalresearch, fastapi, sqlalchemy, pydantic; print('ok')" 2>$null | Out-Null
    $importsOk = ($LASTEXITCODE -eq 0)
}
$needInstall = $ForceInstall -or -not $importsOk -or ($recorded -ne $depsHash)
if ($SkipInstall) {
    Write-Note "dependency installation skipped by request"
} elseif ($needInstall) {
    Write-Step "Installing dependencies (free and open-source only; this only runs when requirements change)"
    if (-not (Test-Path $depsStamp)) {
        & $VenvPython -m pip install --upgrade pip --quiet --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { Fail "pip upgrade failed" }
    }
    & $VenvPython -m pip install -r requirements.txt --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { Fail "dependency install failed" }
    & $VenvPython -m pip install -e . --quiet --disable-pip-version-check
    if ($LASTEXITCODE -ne 0) { Fail "installing the legalresearch package failed" }
    if ($Test) {
        & $VenvPython -m pip install pytest httpx --quiet --disable-pip-version-check
        if ($LASTEXITCODE -ne 0) { Fail "installing the test tooling failed" }
    }
    Set-Content -Path $depsStamp -Value $depsHash -Encoding ascii
} else {
    Write-Note "Python dependencies unchanged (hash $($depsHash.Substring(0, 12)))"
}

# ------------------------------------------------------------------- backup-only mode
if ($Backup) {
    Write-Step "Creating and verifying an online backup"
    & $VenvPython -m legalresearch.cli ops backup --backup-action create --label launcher
    if ($LASTEXITCODE -ne 0) { Fail "backup failed; nothing was deleted and no migration was attempted" }
    Write-Host ""
    Write-Host "backup complete" -ForegroundColor Green
    exit 0
}

# ------------------------------------------------- pending schema migration -> backup first
Write-Step "Checking the schema and the database file"
$planLine = & $VenvPython -c "from legalresearch.db import migrations as m; from legalresearch.config import get_settings; p = m.plan(); print('%d|%s' % (len(p['pending']), get_settings().database_path))"
if ($LASTEXITCODE -ne 0 -or -not $planLine) { Fail "could not read the migration plan" }
$planText = ($planLine | Select-Object -Last 1).ToString().Trim()
$pendingText, $dbPath = $planText.Split('|', 2)
$pending = [int]$pendingText
Write-Note "pending schema steps: $pending"
if ($pending -gt 0 -and (Test-Path $dbPath)) {
    Write-Step "Pending migration found; taking a verified pre-migration backup first"
    & $VenvPython -m legalresearch.cli ops backup --backup-action create --label pre-migration
    if ($LASTEXITCODE -ne 0) { Fail "pre-migration backup failed; refusing to migrate an unprotected database" }
} elseif ($pending -gt 0) {
    Write-Note "the database does not exist yet; there is nothing to back up before creating it"
}

Write-Step "Preparing the database (additive only; never drops a table)"
& $VenvPython -m legalresearch.cli init
if ($LASTEXITCODE -ne 0) { Fail "legalresearch.cli init failed" }

# ------------------------------------------------------------------------- diagnostic mode
if ($Diagnose) {
    Write-Step "Operations diagnostic"
    & $VenvPython -m legalresearch.cli ops diagnose
    if ($LASTEXITCODE -ne 0) { Fail "the diagnostic command failed" }
    Write-Step "Recorded server state"
    Show-Status
    $state = Read-State
    if ($state) { Show-LogTail $state.log_err 25 }
    exit 0
}

# -------------------------------------------------------------------------------- tests
if ($Test) {
    Write-Step "Running the test suite"
    & $VenvPython -m pytest tests -q
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "tests reported failures; read the output above before trusting a result"
    } else {
        Write-Note "tests passed"
    }
}

# -------------------------------------------------------------------- budget and local model
Write-Step "Budget and local model before you run anything"
& $VenvPython -c @"
from legalresearch.config import get_settings
s = get_settings()
print('    project budget             INR %.2f' % s.default_project_budget_inr)
print('    paid-API budget            INR %.2f' % s.default_paid_api_budget_inr)
print('    paid APIs globally allowed %s' % s.allow_paid_apis)
print('    offline mode               %s' % s.offline_mode)
print('    LLM backend                %s' % s.llm_backend)
print('    LLM model                  %s' % s.ollama_model)
"@
if ($LASTEXITCODE -ne 0) { Fail "settings check failed" }
$settingsLine = & $VenvPython -c "from legalresearch.config import get_settings; s=get_settings(); print('%s|%s|%s' % (s.llm_backend, s.ollama_model, s.ollama_base_url))"
if ($LASTEXITCODE -ne 0) { Fail "settings check failed" }
$backend, $modelName, $ollamaUrl = ($settingsLine | Select-Object -Last 1).ToString().Split('|', 3)
if ($backend -match 'ollama') {
    $reachable = $false
    try {
        $tags = Invoke-RestMethod -Uri "$($ollamaUrl.TrimEnd('/'))/api/tags" -TimeoutSec 2
        $names = @($tags.models | ForEach-Object { $_.name })
        $reachable = $true
    } catch { $names = @() }
    if (-not $reachable) {
        Write-Warn "Ollama is not answering at $ollamaUrl. Start the Ollama app, then re-run."
        Write-Warn "Research steps that need a model will report the outage; no other model is substituted."
    } elseif ($names -notcontains $modelName -and $names -notcontains "${modelName}:latest") {
        Write-Warn "Ollama is running but $modelName is not installed. Install it with: ollama pull $modelName"
        Write-Warn "Until then a model-backed step will report 'model_missing'; it will not silently substitute."
    } else {
        Write-Note "Ollama is reachable and $modelName is present"
    }
}

# ----------------------------------------------------------------------- web client build
$DashboardPort = 8501
$ServeWeb = $false
$Mode = 'api'
$LaunchPort = $Port
$Url = "http://localhost:$Port/"

if ($Dashboard) {
    $Mode = 'dashboard'
    $LaunchPort = $DashboardPort
    $Url = "http://localhost:$DashboardPort/"
} elseif (-not $SkipWeb) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) {
        Write-Warn "Node.js/npm was not found. Serving the API only; install Node 18+ from nodejs.org to use the workbench."
        $Mode = 'api'
    } else {
        $nodeVersion = ''
        try { $nodeVersion = (& node --version).ToString() } catch { }
        $buildSeed = "node=$nodeVersion"
        $seedFiles = @()
        $seedFiles += Get-ChildItem (Join-Path $Frontend 'src') -Recurse -File -ErrorAction SilentlyContinue
        foreach ($name in @('package.json', 'package-lock.json', 'index.html', 'vite.config.ts',
                            'vite.config.js', 'tsconfig.json', 'tsconfig.app.json', 'tsconfig.node.json',
                            'tailwind.config.js', 'tailwind.config.ts', 'postcss.config.js')) {
            $candidate = Join-Path $Frontend $name
            if (Test-Path $candidate) { $seedFiles += Get-Item $candidate }
        }
        foreach ($file in ($seedFiles | Sort-Object FullName)) {
            $buildSeed += "|$($file.FullName)|$($file.Length)|$($file.LastWriteTimeUtc.Ticks)"
        }
        $buildHash = Get-Sha256 $buildSeed
        $buildStamp = Join-Path $Frontend '.lrp-build-hash'
        $distIndex = Join-Path $Frontend 'dist\index.html'
        $nodeModules = Join-Path $Frontend 'node_modules'
        $lockHash = ''
        if (Test-Path (Join-Path $Frontend 'package-lock.json')) {
            $lockHash = Get-Sha256 ("$nodeVersion|" + (Get-FileSha (Join-Path $Frontend 'package-lock.json')))
        }
        $nodeStamp = Join-Path $Frontend '.lrp-node-hash'
        $recordedNode = ''
        if (Test-Path $nodeStamp) { $recordedNode = (Get-Content $nodeStamp -Raw).Trim() }

        if ((Test-Path $nodeModules) -and $recordedNode -eq $lockHash) {
            Write-Note "frontend node_modules unchanged (Node $nodeVersion)"
        } else {
            Write-Step "Installing frontend dependencies (from package-lock.json)"
            Push-Location $Frontend
            try {
                npm ci --no-audit --no-fund
                if ($LASTEXITCODE -ne 0) { npm install --no-audit --no-fund }
                if ($LASTEXITCODE -ne 0) { Fail "npm install failed" }
            } finally { Pop-Location }
            Set-Content -Path $nodeStamp -Value $lockHash -Encoding ascii
        }

        $recordedBuild = ''
        if (Test-Path $buildStamp) { $recordedBuild = (Get-Content $buildStamp -Raw).Trim() }
        if (-not $ForceBuild -and (Test-Path $distIndex) -and $recordedBuild -eq $buildHash) {
            Write-Note "frontend build is up to date (hash $($buildHash.Substring(0, 12)))"
        } else {
            Write-Step "Building the web client"
            Push-Location $Frontend
            try { npm run build } finally { Pop-Location }
            if ($LASTEXITCODE -ne 0) { Fail "npm run build failed" }
            if (-not (Test-Path $distIndex)) { Fail "the build produced no dist/index.html" }
            Set-Content -Path $buildStamp -Value $buildHash -Encoding ascii
        }
        $ServeWeb = $true
        $Mode = 'web'
    }
} else {
    Write-Note "API only (-SkipWeb); no client build is required"
}

# ------------------------------------------------------------- already running? port free?
$state = Read-State
$owned = Get-OwnedProcess $state
if ($owned) {
    $samePort = [int]$state.port -eq $LaunchPort
    if ($samePort -and -not $Restart -and -not $Update) {
        Write-Step "Already running (pid $($owned.Id)) on $($state.url)"
        Show-Status
        if (-not $NoBrowser -and -not $SkipWeb -and $state.mode -ne 'api') { Start-Process $state.url }
        exit 0
    }
    if (-not $Restart -and -not $Update) {
        Write-Warn "an instance is running on port $($state.port); pass -Port $($state.port) or -Restart"
    }
}
if (Test-Port $LaunchPort) {
    Fail "port $LaunchPort is already in use by another program. Stop it, or run with -Port <free-port>."
}

# ------------------------------------------------------------------------------ start
if ($Mode -eq 'dashboard') {
    Write-Step "Starting the Streamlit dashboard on $Url"
    $arguments = @('-m', 'streamlit', 'run', 'src\legalresearch\ui\app.py',
                   '--server.port', "$DashboardPort", '--server.address', '127.0.0.1',
                   '--browser.gatherUsageStats', 'false')
} elseif ($Mode -eq 'web') {
    Write-Step "Starting the API and web client on $Url"
    $arguments = @('-m', 'legalresearch.cli', 'serve', 'web', '--port', "$Port")
} else {
    Write-Step "Starting the JSON API on http://localhost:$Port/api/v1"
    $arguments = @('-m', 'legalresearch.cli', 'serve', 'api', '--port', "$Port")
    $Url = "http://localhost:$Port/api/v1/docs"
}

if (-not (Test-Path $RunDir)) { New-Item -ItemType Directory -Path $RunDir | Out-Null }
$stamp = (Get-Date).ToString('yyyyMMdd-HHmmss')
$outLog = Join-Path $RunDir "server-$stamp.out.log"
$errLog = Join-Path $RunDir "server-$stamp.err.log"
$process = Start-Process -FilePath $VenvPython -ArgumentList $arguments -WorkingDirectory $Root `
    -WindowStyle Hidden -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog

$stateObject = [ordered]@{
    pid = $process.Id
    port = $LaunchPort
    mode = $Mode
    url = $Url
    started_at = (Get-Date).ToUniversalTime().ToString('o')
    python = $VenvPython
    log_out = $outLog
    log_err = $errLog
}
$stateObject | ConvertTo-Json | Set-Content -Path $StateFile -Encoding utf8

Write-Note "pid $($process.Id); waiting for the local process to answer"
$healthy = $false
if ($Mode -eq 'dashboard') { $healthy = Wait-Tcp $LaunchPort 60 } else { $healthy = Wait-Api $LaunchPort 90 $process }

if (-not $healthy) {
    Write-Host ""
    Write-Host "The process did not become healthy." -ForegroundColor Red
    Write-Host "    stdout: $outLog"
    Write-Host "    stderr: $errLog"
    Show-LogTail $errLog 30
    if (-not $process.HasExited) {
        Write-Warn "the process is still alive but not answering; run -Stop before retrying"
    } else {
        Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
    }
    exit 1
}

Write-Host ""
Write-Host "LexResearch AI is running" -ForegroundColor Green
if ($Mode -eq 'web') {
    Write-Host "    workbench   http://localhost:$Port/" -ForegroundColor Green
    Write-Host "    JSON API    http://localhost:$Port/api/v1"
    Write-Host "    API docs    http://localhost:$Port/api/v1/docs"
} elseif ($Mode -eq 'dashboard') {
    Write-Host "    dashboard   http://localhost:$DashboardPort/" -ForegroundColor Green
} else {
    Write-Host "    JSON API    http://localhost:$Port/api/v1"
    Write-Host "    API docs    http://localhost:$Port/api/v1/docs"
}
Write-Host "    stop        powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Stop"
Write-Host "    status      powershell -ExecutionPolicy Bypass -File .\install_and_launch.ps1 -Status"
Write-Host "    logs        $outLog"
Write-Host "                $errLog"

if (-not $NoBrowser) { Start-Process $Url }
exit 0
