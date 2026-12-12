[CmdletBinding()]
param(
    [switch]$InstallScheduledTasks,
    [switch]$LaunchDashboards
)

$ErrorActionPreference = "Stop"

# Safe, fast-forward-only updater for the three coordinated workspaces.
# Untracked user files are preserved. Any tracked local edit blocks the update.
$osRoot = Split-Path -Parent $PSScriptRoot
$userRoot = Split-Path -Parent $osRoot

$projects = @(
    @{
        Name = "Trading OS v12"
        Path = $osRoot
        Branch = "project/engine-build-and-requirements-baseline"
        Compile = @("-m", "compileall", "-q", "app.py", "hub_app.py", "run_scan.py", "run_after_hours_radar.py", "run_angelone_feed.py", "run_angelone_feed_worker.py", "run_mstock_feed.py", "telegram_push.py", "scanner", "market_structure", "tests", "tools")
        Test = @("-m", "pytest", "-q")
    },
    @{
        Name = "Options Buying"
        Path = (Join-Path $userRoot "NIFTY-Options-Buying-Intelligence")
        Branch = "feature/shared-preopen-market-map-buying"
        Compile = @("-m", "compileall", "-q", "app.py", "analytics", "brokers", "core", "config", "paper", "risk", "scripts", "strategies", "tests", "tools")
        Test = @("-m", "pytest", "-q")
    },
    @{
        Name = "Options Selling"
        Path = (Join-Path $userRoot "VIX-Options-Intelligence")
        Branch = "feature/shared-preopen-market-map-selling"
        Compile = @("-m", "compileall", "-q", "app.py", "analytics", "brokers", "dashboard", "data", "intelligence", "paper", "risk", "scripts", "strategies", "tests", "tools")
        Test = @("-m", "pytest", "-q")
    }
)

function Invoke-Git {
    param(
        [Parameter(Mandatory = $true)][string]$Directory,
        [Parameter(Mandatory = $true)][string[]]$GitArguments
    )
    $output = & git -C $Directory @GitArguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "Git command failed in ${Directory}: git $($GitArguments -join ' ') $($output -join ' ')"
    }
    return ($output -join [Environment]::NewLine).Trim()
}

function Invoke-ProjectPython {
    param(
        [Parameter(Mandatory = $true)][hashtable]$Project,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$Label
    )
    $python = Join-Path $Project.Path ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python)) {
        throw "$($Project.Name): virtual-environment Python not found: $python"
    }
    Write-Host ""
    Write-Host "[$($Project.Name)] $Label" -ForegroundColor Cyan
    Push-Location $Project.Path
    try {
        & $python @Arguments
        if ($LASTEXITCODE -ne 0) {
            throw "$($Project.Name): $Label failed with exit code $LASTEXITCODE."
        }
    }
    finally {
        Pop-Location
    }
}

Write-Host ""
Write-Host "===== PREFLIGHT: ALL THREE CHECKOUTS =====" -ForegroundColor Cyan
foreach ($project in $projects) {
    if (-not (Test-Path -LiteralPath $project.Path)) {
        throw "$($project.Name): project folder not found: $($project.Path)"
    }
    $branch = Invoke-Git -Directory $project.Path -GitArguments @("branch", "--show-current")
    if ($branch -ne $project.Branch) {
        throw "$($project.Name): expected branch '$($project.Branch)' but current branch is '$branch'. No checkout was switched."
    }

    $status = Invoke-Git -Directory $project.Path -GitArguments @("status", "--porcelain", "--untracked-files=all")
    if ($status) {
        $trackedChanges = @($status -split "\r?\n" | Where-Object {
            $_.Length -ge 2 -and $_.Substring(0, 2) -ne "??"
        })
        if ($trackedChanges.Count -gt 0) {
            throw "$($project.Name): tracked local changes detected. Commit or safely back them up before updating: $($trackedChanges -join '; ')"
        }
        Write-Host "$($project.Name): untracked files detected; they will be preserved." -ForegroundColor Yellow
    }

    $python = Join-Path $project.Path ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python)) {
        throw "$($project.Name): virtual-environment Python not found: $python"
    }
    Write-Host "$($project.Name): branch and working tree checks passed." -ForegroundColor Green
}

Write-Host ""
Write-Host "===== FETCH AND VERIFY ALL REMOTE BRANCHES =====" -ForegroundColor Cyan
foreach ($project in $projects) {
    $refspec = "+refs/heads/$($project.Branch):refs/remotes/origin/$($project.Branch)"
    Invoke-Git -Directory $project.Path -GitArguments @("fetch", "origin", $refspec) | Out-Null
    $project.RemoteRef = "origin/$($project.Branch)"
    $project.LocalHead = Invoke-Git -Directory $project.Path -GitArguments @("rev-parse", "HEAD")
    $project.RemoteHead = Invoke-Git -Directory $project.Path -GitArguments @("rev-parse", $project.RemoteRef)

    & git -C $project.Path merge-base --is-ancestor $project.LocalHead $project.RemoteHead
    if ($LASTEXITCODE -ne 0) {
        throw "$($project.Name): local HEAD is not an ancestor of $($project.RemoteRef). Refusing rebase, reset, or force update."
    }
    Write-Host "$($project.Name): remote branch verified." -ForegroundColor Green
}

Write-Host ""
Write-Host "===== FAST-FORWARD UPDATE ALL CHECKOUTS =====" -ForegroundColor Cyan
foreach ($project in $projects) {
    if ($project.LocalHead -ne $project.RemoteHead) {
        Invoke-Git -Directory $project.Path -GitArguments @("merge", "--ff-only", $project.RemoteRef) | Out-Null
        Write-Host "$($project.Name): fast-forwarded to $($project.RemoteHead)." -ForegroundColor Green
    }
    else {
        Write-Host "$($project.Name): already current." -ForegroundColor Green
    }
}
Write-Host ""
Write-Host "===== LOCAL COMPILE AND TEST VALIDATION =====" -ForegroundColor Cyan
foreach ($project in $projects) {
    Invoke-ProjectPython -Project $project -Arguments $project.Compile -Label "Compile"
    Invoke-ProjectPython -Project $project -Arguments $project.Test -Label "Tests"
}

Write-Host ""
Write-Host "ALL THREE LOCAL PROJECTS PASSED COMPILE AND TEST VALIDATION." -ForegroundColor Green
Write-Host "Broker order placement: DISABLED. Broker connections remain read-only."
Write-Host "Paper monitoring only applies to entries explicitly approved by the user."

if ($InstallScheduledTasks) {
    Write-Host ""
    Write-Host "===== INSTALLING OPT-IN SCHEDULED TASKS =====" -ForegroundColor Cyan
    & (Join-Path $osRoot "tools\install_preopen_market_map_task.ps1")
    & (Join-Path $projects[1].Path "tools\install_buying_monitor_task.ps1")
    & (Join-Path $projects[2].Path "tools\install_selling_monitor_task.ps1")
}

if ($LaunchDashboards) {
    Write-Host ""
    Write-Host "===== LAUNCHING DASHBOARDS =====" -ForegroundColor Cyan
    & (Join-Path $osRoot "Start_Trading_Intelligence_Hub.ps1")
}

Write-Host ""
Write-Host "Update and validation procedure completed." -ForegroundColor Green
if (-not $InstallScheduledTasks) {
    Write-Host "Scheduled tasks were not changed. Add -InstallScheduledTasks only after reviewing the local setup."
}
if (-not $LaunchDashboards) {
    Write-Host "Dashboards were not started. Add -LaunchDashboards when ready."
}
