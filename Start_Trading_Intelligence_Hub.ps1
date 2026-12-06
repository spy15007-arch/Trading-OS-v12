$ErrorActionPreference = "Stop"

# One browser Control Centre with three isolated local Streamlit workspaces.
# Existing healthy dashboards on ports 8502/8503 are reused, never stopped.
$root = $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA "TradingIntelligenceHub\logs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null

$apps = @(
    @{
        Name = "OptionsBuying"
        Directory = "C:\Users\ritay\NIFTY-Options-Buying-Intelligence"
        Python = "C:\Users\ritay\NIFTY-Options-Buying-Intelligence\.venv\Scripts\python.exe"
        Entry = "app.py"
        Port = 8502
    },
    @{
        Name = "OptionsSelling"
        Directory = "C:\Users\ritay\VIX-Options-Intelligence"
        Python = "C:\Users\ritay\VIX-Options-Intelligence\.venv\Scripts\python.exe"
        Entry = "app.py"
        Port = 8503
    },
    @{
        Name = "EquityScanner"
        Directory = $root
        Python = (Join-Path $root ".venv\Scripts\python.exe")
        Entry = "app.py"
        Port = 8514
    },
    @{
        Name = "ControlCentre"
        Directory = $root
        Python = (Join-Path $root ".venv\Scripts\python.exe")
        Entry = "hub_app.py"
        Port = 8510
    }
)

function Test-StreamlitHealth {
    param([int]$Port)
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/_stcore/health" -UseBasicParsing -TimeoutSec 2
        return ($response.StatusCode -eq 200)
    }
    catch {
        return $false
    }
}

function Test-PortListening {
    param([int]$Port)
    try {
        $listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1
        return ($null -ne $listener)
    }
    catch {
        return $false
    }
}

function Start-OrReuseStreamlit {
    param([hashtable]$App)

    if (Test-StreamlitHealth -Port $App.Port) {
        Write-Host "$($App.Name): already running on port $($App.Port); reusing it." -ForegroundColor Green
        return
    }

    if (Test-PortListening -Port $App.Port) {
        throw "Port $($App.Port) is occupied by a service that is not responding as Streamlit. Nothing was stopped. Check the port before retrying."
    }

    if (-not (Test-Path -LiteralPath $App.Directory)) {
        throw "Project folder not found: $($App.Directory)"
    }
    if (-not (Test-Path -LiteralPath $App.Python)) {
        throw "Project Python environment not found: $($App.Python)"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $App.Directory $App.Entry))) {
        throw "Application file not found: $(Join-Path $App.Directory $App.Entry)"
    }

    $stdout = Join-Path $logDir "$($App.Name).out.log"
    $stderr = Join-Path $logDir "$($App.Name).err.log"
    $arguments = @(
        "-m", "streamlit", "run", $App.Entry,
        "--server.address=127.0.0.1",
        "--server.port=$($App.Port)",
        "--server.headless=true"
    )
    $startParams = @{
        FilePath = $App.Python
        ArgumentList = $arguments
        WorkingDirectory = $App.Directory
        WindowStyle = "Hidden"
        RedirectStandardOutput = $stdout
        RedirectStandardError = $stderr
        PassThru = $true
    }
    Start-Process @startParams | Out-Null

    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        Start-Sleep -Seconds 1
        if (Test-StreamlitHealth -Port $App.Port) {
            Write-Host "$($App.Name): READY on port $($App.Port)." -ForegroundColor Green
            return
        }
    }

    throw "$($App.Name) did not become healthy on port $($App.Port). Check logs in $logDir. No existing dashboard was stopped."
}

Write-Host ""
Write-Host "===== STARTING TRADING INTELLIGENCE CONTROL CENTRE =====" -ForegroundColor Cyan

foreach ($app in $apps) {
    Start-OrReuseStreamlit -App $app
}

$hubUrl = "http://127.0.0.1:8510"
Write-Host ""
Write-Host "CONTROL CENTRE READY: $hubUrl" -ForegroundColor Green
Write-Host "One browser tab contains Buying, Selling and Equity Scanner workspaces."
Write-Host "Existing dashboards on ports 8502/8503 were reused if healthy; none were stopped."
Write-Host "Startup logs: $logDir"

Start-Process $hubUrl
