param([switch]$OpenBrowser)

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
$installedPython = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "Creating virtual environment in .venv..." -ForegroundColor Cyan
    if (Test-Path -LiteralPath $installedPython) {
        & $installedPython -m venv .venv
    } elseif (Get-Command uv -ErrorAction SilentlyContinue) {
        uv venv --python 3.12 --seed .venv
    } elseif (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.12 -m venv .venv
    } else {
        python -m venv .venv
    }
    if ($LASTEXITCODE -ne 0) { throw "Install Python 3.12 or uv, then run this launcher again." }
}

Write-Host "Checking FireSense dependencies..." -ForegroundColor Cyan
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv pip install --python $python --quiet -r requirements.txt
} else {
    & $python -m pip install --disable-pip-version-check --quiet -r requirements.txt
}
if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed. Check the error above." }

$port = if ($env:PORT) { [int]$env:PORT } else { 5000 }
$listeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
if ($listeners.Port -contains $port) {
    if ($env:PORT) { throw "Port $port is already in use. Stop its server or change PORT." }
    Write-Host "Port 5000 is busy. Using another local port." -ForegroundColor Yellow
    while ($listeners.Port -contains $port) { $port++ }
}
$env:PORT = "$port"
$url = "http://127.0.0.1:$port"
Write-Host ""
Write-Host "FireSense local server starting at $url" -ForegroundColor Green
Write-Host "Register your station at $url/register" -ForegroundColor Cyan
Write-Host "Press Ctrl+C to stop." -ForegroundColor DarkGray
Write-Host ""

if ($OpenBrowser) {
    $env:FIRESENSE_OPEN_BROWSER = "1"
}
& $python app.py
if ($LASTEXITCODE -ne 0) { throw "FireSense stopped. Check the server output above." }
