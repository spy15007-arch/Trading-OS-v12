# Local update and acceptance procedure

This procedure updates the three coordinated Windows checkouts without overwriting local work.

## Preconditions

- Keep the existing project folders side by side under `C:\Users\ritay`.
- Keep each project's local `.env` file in place. Credentials and TOTP secrets must remain local and must never be pasted into chat or committed.
- The updater requires the expected feature branch to already be checked out in each repository.
- Untracked local files are preserved. Any tracked local modification blocks the entire preflight before updates begin.
- The updater uses explicit remote-tracking refspecs and fast-forward-only merges. It never switches branches, rebases, resets, stashes, deletes files, or force-pushes.

## Update and validate

Open Windows PowerShell 5.1 and run:

```powershell
Set-Location "C:\Users\ritay\Trading-OS-v12"
# Applies only to this PowerShell window; no machine-wide policy change.
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\tools\update_validate_launch.ps1
```

The script checks all three repositories before updating any of them, then updates only these branches:

| Project | Branch |
|---|---|
| Trading OS v12 | `project/engine-build-and-requirements-baseline` |
| Options Buying | `feature/shared-preopen-market-map-buying` |
| Options Selling | `feature/shared-preopen-market-map-selling` |

It runs compile checks and `pytest -q` in each local virtual environment. If a checkout has tracked edits, the branch differs, a fast-forward is not possible, or any test fails, it stops and reports the issue. Review and back up local changes before retrying; do not use reset/clean as a workaround.

## Optional scheduled tasks and dashboard launch

Only after all local compile and test checks pass, the following opt-in switches are available:

```powershell
.\tools\update_validate_launch.ps1 -InstallScheduledTasks
.\tools\update_validate_launch.ps1 -LaunchDashboards
```

The first installs the pre-open market-map task and the Buying/Selling paper-monitor tasks. The second starts or reuses the dashboards through the existing launcher. They are separate switches so normal updates do not silently change Task Scheduler or start applications.

The pre-open task is intended for 08:35 IST on weekdays. The market-map generator must skip holidays, non-standard sessions, and late starts. Monitor tasks only observe paper trades that were explicitly approved in their respective dashboard. Neither task may place, modify, or cancel broker orders.

## Acceptance checklist

1. All three local compile checks and test suites pass.
2. The shared Angel One feed is started once by the Equity Scanner and reports `CONNECTED` plus `RECEIVING`; a fresh heartbeat by itself is insufficient.
3. NIFTY, BANKNIFTY and SENSEX spot ticks and index candle files have current exchange timestamps and the expected instrument-master tokens. India VIX is a risk filter only.
4. Control Centre and both options workspaces show the same feed health; stale/missing per-instrument quotes remain visibly stale or unavailable.
5. The pre-open task creates immutable maps only before 09:15 IST for a verified regular session. Check its log and all three index snapshots.
6. Buying and Selling monitor tasks start without opening another WebSocket and monitor only previously user-approved paper entries.
7. Confirm the dashboard text says **Broker order placement: DISABLED**. No live order APIs are to be called.
8. Confirm equity scanner Telegram schedules and the 10:00/10:30 IST notifications remain unchanged.

Hosted GitHub CI is not a substitute for this Windows/live-feed acceptance. Do not treat the system as live-validated until the local checks above have been observed on the user's PC.
