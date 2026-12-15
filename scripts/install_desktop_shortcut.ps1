# Create (or remove) the LexResearch AI desktop and Start Menu shortcuts.
#
# The shortcut runs the app with pythonw.exe, so no console window appears:
#   - starts the local FastAPI server on 127.0.0.1 (first free port from 8030)
#   - opens the app in a native WebView window
#   - closing the window stops the server
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_desktop_shortcut.ps1
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_desktop_shortcut.ps1 -Launch
#   powershell -ExecutionPolicy Bypass -File .\scripts\install_desktop_shortcut.ps1 -Remove
[CmdletBinding()]
param(
    [switch]$Launch,
    [switch]$Remove,
    [string]$Name = 'LexResearch AI'
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$Pythonw = Join-Path $Root '.venv\Scripts\pythonw.exe'
$Launcher = Join-Path $Root 'desktop\desktop_app.py'
$Icon = Join-Path $Root 'desktop\lexresearch.ico'
$Desktop = [Environment]::GetFolderPath('Desktop')
$Programs = [Environment]::GetFolderPath('Programs')
$StartMenuDir = Join-Path $Programs 'LexResearch AI'
$DesktopLink = Join-Path $Desktop "$Name.lnk"
$StartMenuLink = Join-Path $StartMenuDir "$Name.lnk"

if ($Remove) {
    foreach ($path in @($DesktopLink, $StartMenuLink)) {
        if (Test-Path $path) { Remove-Item -LiteralPath $path -Force; Write-Host "removed  $path" }
    }
    if (Test-Path $StartMenuDir) {
        $left = Get-ChildItem -LiteralPath $StartMenuDir -Force
        if (-not $left) { Remove-Item -LiteralPath $StartMenuDir -Force }
    }
    Write-Host 'LexResearch AI shortcuts removed.'
    exit 0
}

foreach ($required in @($Python, $Pythonw, $Launcher, $Icon)) {
    if (-not (Test-Path $required)) {
        throw "missing: $required. Run install_and_launch.ps1 once and rebuild the icon with scripts/build_desktop_icon.py."
    }
}

& $Python -c "import webview" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'installing the native window dependency (pywebview)...'
    & $Python -m pip install --disable-pip-version-check "pywebview>=5.4,<7.0"
    if ($LASTEXITCODE -ne 0) {
        throw 'pywebview could not be installed. Run: .venv\Scripts\python -m pip install -r requirements.txt'
    }
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($DesktopLink)
$shortcut.TargetPath = $Pythonw
$shortcut.Arguments = "`"$Launcher`""
$shortcut.WorkingDirectory = $Root
$shortcut.IconLocation = "$Icon,0"
$shortcut.Description = 'LexResearch AI - local legal research workstation'
$shortcut.WindowStyle = 7
$shortcut.Save()
Write-Host "created  $DesktopLink"

if (-not (Test-Path $StartMenuDir)) { New-Item -ItemType Directory -Path $StartMenuDir | Out-Null }
$start = $shell.CreateShortcut($StartMenuLink)
$start.TargetPath = $Pythonw
$start.Arguments = "`"$Launcher`""
$start.WorkingDirectory = $Root
$start.IconLocation = "$Icon,0"
$start.Description = 'LexResearch AI - local legal research workstation'
$start.WindowStyle = 7
$start.Save()
Write-Host "created  $StartMenuLink"

if ($Launch) {
    Start-Process -FilePath $Pythonw -ArgumentList "`"$Launcher`"" -WorkingDirectory $Root
    Write-Host 'LexResearch AI is starting in its own window.'
}
