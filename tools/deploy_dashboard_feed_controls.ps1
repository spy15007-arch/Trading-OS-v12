[CmdletBinding()]
param(
    [string]$RepoPath = (Get-Location).Path
)

$ErrorActionPreference = "Stop"
$targetBranch = "project/engine-build-and-requirements-baseline"
$remoteRef = "origin/$targetBranch"

function Invoke-Git {
    param([string[]]$GitArgs)
    & git @GitArgs
    if ($LASTEXITCODE -ne 0) {
        throw "Git command failed: git $($GitArgs -join ' ')"
    }
}

Push-Location $RepoPath
try {
    $inside = & git rev-parse --is-inside-work-tree 2>$null
    if ($LASTEXITCODE -ne 0 -or $inside -ne "true") {
        throw "Not inside a Git working tree: $RepoPath"
    }

    $root = (& git rev-parse --show-toplevel).Trim()
    $repoName = Split-Path $root -Leaf
    if ($repoName -ne "Trading-OS-v12") {
        throw "Unexpected repository '$repoName'. Expected Trading-OS-v12."
    }

    $currentBranch = (& git branch --show-current).Trim()
    if (-not $currentBranch) {
        throw "Detached HEAD detected. Switch to your project branch before running this update."
    }

    $upstream = (& git rev-parse --abbrev-ref --symbolic-full-name '@{u}' 2>$null)
    if ($LASTEXITCODE -ne 0 -or $upstream.Trim() -ne $remoteRef) {
        throw "Current branch '$currentBranch' must track '$remoteRef'. No files or processes were changed."
    }

    Write-Host "Repository : $root" -ForegroundColor Cyan
    Write-Host "Branch     : $currentBranch -> $remoteRef" -ForegroundColor Cyan

    $stashBefore = (& git rev-parse -q --verify refs/stash 2>$null)
    if ($LASTEXITCODE -ne 0) { $stashBefore = "" }

    $status = @(& git status --porcelain)
    if ($status.Count -gt 0) {
        Write-Host "Saving tracked and untracked local changes before updating..." -ForegroundColor Yellow
        Invoke-Git @("stash", "push", "--include-untracked", "-m", "Trading OS pre-dashboard-feed-controls deployment backup")
    }

    $stashAfter = (& git rev-parse -q --verify refs/stash 2>$null)
    if ($LASTEXITCODE -ne 0) { $stashAfter = "" }
    $createdStash = ($stashAfter -and $stashAfter -ne $stashBefore)
    if ($createdStash) {
        $stashRef = $stashAfter.Trim()
        Write-Host "Local changes backed up in stash $stashRef (the backup will be retained)." -ForegroundColor Yellow
    }

    try {
        Invoke-Git @("fetch", "origin", $targetBranch)
        Invoke-Git @("merge", "--no-edit", $remoteRef)
    }
    catch {
        Write-Warning "Remote update did not complete. Attempting to restore your saved local changes."
        if ($createdStash) {
            $mergeInProgress = Test-Path (Join-Path $root ".git/MERGE_HEAD")
            if ($mergeInProgress) { & git merge --abort | Out-Host }
            & git stash apply --index $stashRef
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "Local changes remain safely saved in stash $stashRef. Do not run git reset."
            }
        }
        throw
    }

    if ($createdStash) {
        Write-Host "Restoring your pre-existing local changes (backup stash retained)..." -ForegroundColor Yellow
        & git stash apply --index $stashRef
        if ($LASTEXITCODE -ne 0) {
            Write-Warning "Some local changes need conflict resolution. Your complete backup remains in stash $stashRef."
            Write-Warning "No reset, clean, or force operation was run."
            throw "Local changes could not be reapplied cleanly."
        }
    }

    $python = Join-Path $root ".venv\Scripts\python.exe"
    if (-not (Test-Path $python)) { throw "Project Python environment not found: $python" }

    Write-Host ""
    Write-Host "===== PYTHON SYNTAX CHECK =====" -ForegroundColor Cyan
    & $python -m compileall -q app.py hub_app.py dashboard run_angelone_feed.py run_mstock_feed.py
    if ($LASTEXITCODE -ne 0) { throw "Python syntax check failed." }

    Write-Host ""
    Write-Host "===== FULL TEST SUITE =====" -ForegroundColor Cyan
    & $python -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Unit tests failed. Review output before restarting dashboards." }

    Write-Host ""
    Write-Host "UPDATE AND VALIDATION PASSED." -ForegroundColor Green
    Write-Host "Dashboard feed controls are now installed in this working tree."
    Write-Host "No existing broker feed or Streamlit dashboard was stopped or restarted."
    Write-Host "Review the existing feed consoles before starting new dashboard-owned connections."
    if ($createdStash) {
        Write-Host "Backup stash retained: $stashRef" -ForegroundColor Yellow
    }
}
finally {
    Pop-Location
}
