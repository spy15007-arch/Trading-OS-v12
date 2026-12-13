"""Shared, idempotent lifecycle controls for read-only market-data feeds."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
SHARED = Path.home() / ".trading_intelligence"
FEEDS = {
    "Angel One": {
        "runner": ROOT / "run_angelone_feed.py",
        "status": SHARED / "angelone_shared" / "feed_status.json",
        "service_status": SHARED / "angelone_shared" / "supervisor_status.json",
        "launch_record": SHARED / "angelone_shared" / "dashboard_launch.json",
        "start_lock": SHARED / "angelone_shared" / "dashboard_start.lock",
        "pid_keys": ("supervisor_pid",),
    },
    "m.Stock": {
        "runner": ROOT / "run_mstock_feed.py",
        "status": SHARED / "mstock_shared" / "feed_status.json",
        "launch_record": SHARED / "mstock_shared" / "dashboard_launch.json",
        "start_lock": SHARED / "mstock_shared" / "dashboard_start.lock",
        "pid_keys": ("runner_pid",),
    },
}


@dataclass(frozen=True)
class FeedControlResult:
    action: str
    pid: int | None = None
    detail: str = ""


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def read_provider_status(provider: str) -> dict:
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    return _read_json(FEEDS[provider]["status"])


def pid_is_running(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (OSError, ValueError, TypeError):
        return False


def provider_pid(provider: str, status: dict | None = None) -> int | None:
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    payload = status if status is not None else read_provider_status(provider)
    launch_path = FEEDS[provider].get("launch_record")
    if launch_path:
        launch = _read_json(launch_path)
        try:
            value = int(launch.get("pid") or 0)
            if value > 0 and pid_is_running(value):
                return value
        except (TypeError, ValueError):
            pass

    service_path = FEEDS[provider].get("service_status")
    if service_path:
        service = _read_json(service_path)
        if str(service.get("state", "")).upper() == "STOPPED":
            return None
        try:
            value = int(service.get("supervisor_pid") or 0)
            if value > 0:
                return value
        except (TypeError, ValueError):
            pass

    if str(payload.get("connection", "")).upper() == "STOPPED":
        return None
    for key in FEEDS[provider]["pid_keys"]:
        try:
            value = int(payload.get(key) or 0)
            if value > 0:
                return value
        except (TypeError, ValueError):
            continue
    return None


def heartbeat_is_current(status: dict, max_age_seconds: int = 25) -> bool:
    if not isinstance(status, dict) or str(status.get("connection", "")).upper() == "STOPPED":
        return False
    stamp_text = status.get("updated_at_ist")
    if not stamp_text:
        return False
    try:
        stamp = datetime.fromisoformat(str(stamp_text))
        if stamp.tzinfo is None:
            return False
        age = (datetime.now(stamp.tzinfo) - stamp).total_seconds()
        return -5 <= age <= max_age_seconds
    except (TypeError, ValueError, OverflowError):
        return False


def provider_is_running(provider: str, status: dict | None = None) -> bool:
    payload = status if status is not None else read_provider_status(provider)
    return pid_is_running(provider_pid(provider, payload)) or heartbeat_is_current(payload)


def dashboard_stop_supported(provider: str, status: dict | None = None) -> bool:
    """True only when the process advertises a safe, provider-specific graceful-stop channel."""
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    payload = status if status is not None else read_provider_status(provider)
    pid = provider_pid(provider, payload)
    launch = _read_json(FEEDS[provider]["launch_record"])
    try:
        if int(launch.get("pid") or 0) == (pid or -1):
            expected = (
                "dashboard_stop_file_v1" if provider == "Angel One"
                else "process_group_ctrl_break_v1"
            )
            if launch.get("control_channel") == expected:
                return True
    except (TypeError, ValueError):
        pass
    service_path = FEEDS[provider].get("service_status")
    if provider == "Angel One" and service_path:
        service = _read_json(service_path)
        return (
            str(service.get("state", "")).upper() != "STOPPED"
            and service.get("control_channel") == "dashboard_stop_file_v1"
        )
    return False


def _python_executable() -> str:
    """Prefer the Trading OS virtual environment when another dashboard starts its runner."""
    candidates = (
        ROOT / ".venv" / "Scripts" / "python.exe",
        ROOT / ".venv" / "bin" / "python",
    )
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _claim_start_lock(path: Path) -> int | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > 180:
                    path.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            return None
    return None


def connect_provider(provider: str) -> FeedControlResult:
    """Start once; repeated Connect presses never create a second provider process/socket."""
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    config = FEEDS[provider]
    status = read_provider_status(provider)
    pid = provider_pid(provider, status)
    if pid and pid_is_running(pid):
        return FeedControlResult("already_running", pid, "The existing provider process was left untouched.")
    if heartbeat_is_current(status):
        return FeedControlResult(
            "active_unmanaged",
            None,
            "A fresh feed heartbeat exists but no process ID is safely available; no duplicate was started.",
        )

    lock_path = config.get("start_lock") or config["launch_record"].with_suffix(".start.lock")
    lock_fd = _claim_start_lock(lock_path)
    if lock_fd is None:
        status = read_provider_status(provider)
        pid = provider_pid(provider, status)
        if pid and pid_is_running(pid):
            return FeedControlResult("already_running", pid, "Another dashboard started this provider.")
        return FeedControlResult("start_in_progress", pid, "Another dashboard is already starting this provider.")

    try:
        os.write(lock_fd, str(os.getpid()).encode("ascii", errors="ignore"))
        os.close(lock_fd)
        lock_fd = None

        # Recheck after claiming the inter-dashboard lock.
        status = read_provider_status(provider)
        pid = provider_pid(provider, status)
        if pid and pid_is_running(pid):
            return FeedControlResult("already_running", pid, "The existing provider process was left untouched.")
        if heartbeat_is_current(status):
            return FeedControlResult(
                "active_unmanaged",
                None,
                "A fresh feed heartbeat exists but no process ID is safely available; no duplicate was started.",
            )

        runner = config["runner"]
        if not runner.is_file():
            raise FileNotFoundError(f"{provider} runner not found: {runner}")
        flags = 0
        if os.name == "nt":
            if provider == "m.Stock":
                # CREATE_NEW_PROCESS_GROUP is ignored alongside CREATE_NEW_CONSOLE.
                # m.Stock Stop uses CTRL_BREAK_EVENT, so keep its dedicated process group.
                flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            else:
                # Angel One Stop uses a PID-scoped request file, not a console signal.
                flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        process = subprocess.Popen(
            [_python_executable(), str(runner)],
            cwd=str(ROOT),
            stdin=None,
            creationflags=flags,
        )
        launch_path = config["launch_record"]
        _write_json_atomic(launch_path, {
            "provider": provider,
            "pid": int(process.pid),
            "process_group_id": int(process.pid) if os.name == "nt" else None,
            "started_at": datetime.now(IST).isoformat(),
            "control_channel": (
                "dashboard_stop_file_v1" if provider == "Angel One"
                else "process_group_ctrl_break_v1"
            ),
            "market_data": "READ_ONLY",
            "broker_order_placement": "DISABLED",
        })
        return FeedControlResult("started", int(process.pid), "Provider runner launched in read-only mode.")
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
        try:
            lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def stop_provider(provider: str) -> FeedControlResult:
    """Request graceful stop independently of socket state; never force-kill a process."""
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    status = read_provider_status(provider)
    pid = provider_pid(provider, status)
    if not pid:
        if heartbeat_is_current(status):
            return FeedControlResult(
                "legacy_unmanaged",
                None,
                "The feed is reporting a current heartbeat without a target PID. No process was signalled.",
            )
        return FeedControlResult("already_stopped", None, "No active provider process was found.")
    if not pid_is_running(pid):
        return FeedControlResult("already_stopped", pid, "The recorded process is no longer running.")
    if not dashboard_stop_supported(provider, status):
        return FeedControlResult(
            "legacy_unsupported",
            pid,
            "This existing session predates dashboard shutdown control. No process termination was attempted; "
            "use Ctrl+C in its original console once, then future dashboard-started sessions are controllable here.",
        )

    if provider == "Angel One":
        request_path = SHARED / "angelone_shared" / "dashboard_stop.request"
        _write_json_atomic(request_path, {
            "action": "STOP",
            "supervisor_pid": pid,
            "requested_at": datetime.now(IST).isoformat(),
        })
        return FeedControlResult("stop_requested", pid, "PID-scoped graceful stop request written.")

    try:
        if os.name == "nt":
            # Only dashboard-owned sessions advertise a dedicated process group.
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        else:
            os.kill(pid, signal.SIGINT)
    except OSError as exc:
        return FeedControlResult(
            "stop_failed",
            pid,
            f"Could not send graceful stop: {exc}. No force-kill was attempted.",
        )
    return FeedControlResult("stop_requested", pid, "Graceful console break sent to the owned process group.")


def _show_control_result(parent, provider: str, operation: str, result: FeedControlResult) -> None:
    label = f"{provider} {operation}"
    if result.action == "started":
        parent.success(f"{label}: started · PID {result.pid}.")
    elif result.action == "already_running":
        parent.info(f"{label}: already running · PID {result.pid}; no duplicate process started.")
    elif result.action == "active_unmanaged":
        parent.warning(f"{label}: not started. {result.detail}")
    elif result.action == "start_in_progress":
        parent.info(f"{label}: start already in progress. {result.detail}")
    elif result.action == "stop_requested":
        parent.success(f"{label}: graceful stop requested · PID {result.pid}.")
    elif result.action == "already_stopped":
        parent.info(f"{label}: already stopped.")
    elif result.action in {"legacy_unsupported", "legacy_unmanaged", "stop_failed"}:
        parent.warning(f"{label}: {result.detail}")
    else:
        parent.warning(f"{label}: {result.detail or result.action}")


def render_provider_controls(parent, key_prefix: str = "shared_feed") -> None:
    """Render always-clickable, independent Connect/Stop controls for both providers."""
    import streamlit as st

    parent.markdown("### MARKET DATA PROVIDERS · READ ONLY")
    parent.caption("Each provider is independent. Connect never duplicates a running feed; Stop requests graceful shutdown.")
    for provider in ("Angel One", "m.Stock"):
        status = read_provider_status(provider)
        running = provider_is_running(provider, status)
        pid = provider_pid(provider, status)
        connection = str(status.get("connection", "NOT STARTED")).upper()
        health = str(status.get("status", "UNKNOWN")).upper()
        safe_key = provider.lower().replace(".", "").replace(" ", "_")
        with parent.container():
            parent.markdown(f"**{provider.upper()}**")
            parent.caption(
                f"Process: {'RUNNING' if running else 'STOPPED'} · "
                f"Socket: {connection} · Tick health: {health} · "
                f"PID: {pid if pid else 'not published'}"
            )
            connect_col, stop_col = parent.columns(2)
            if connect_col.button(
                f"CONNECT {provider.upper()}",
                key=f"{key_prefix}_connect_{safe_key}",
                type="primary",
                width="stretch",
            ):
                try:
                    result = connect_provider(provider)
                    _show_control_result(parent, provider, "Connect", result)
                    if result.action == "started":
                        st.rerun()
                except Exception as exc:
                    parent.error(f"{provider} Connect failed: {type(exc).__name__}: {exc}")
            if stop_col.button(
                f"STOP {provider.upper()}",
                key=f"{key_prefix}_stop_{safe_key}",
                width="stretch",
            ):
                try:
                    result = stop_provider(provider)
                    _show_control_result(parent, provider, "Stop", result)
                    if result.action == "stop_requested":
                        st.rerun()
                except Exception as exc:
                    parent.error(f"{provider} Stop failed: {type(exc).__name__}: {exc}")
