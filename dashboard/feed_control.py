"""Dashboard-owned lifecycle controls for independent read-only market-data feeds."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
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
        "pid_keys": ("supervisor_pid",),
    },
    "m.Stock": {
        "runner": ROOT / "run_mstock_feed.py",
        "status": SHARED / "mstock_shared" / "feed_status.json",
        "launch_record": SHARED / "mstock_shared" / "dashboard_launch.json",
        "pid_keys": ("runner_pid",),
    },
}


def read_provider_status(provider: str) -> dict:
    config = FEEDS[provider]
    try:
        value = json.loads(config["status"].read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def provider_pid(provider: str, status: dict | None = None) -> int | None:
    payload = status if status is not None else read_provider_status(provider)
    launch_path = FEEDS[provider].get("launch_record")
    if launch_path:
        try:
            launch = json.loads(launch_path.read_text(encoding="utf-8"))
            value = int(launch.get("pid") or 0)
            if value > 0 and pid_is_running(value):
                return value
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    service_path = FEEDS[provider].get("service_status")
    if service_path:
        try:
            service = json.loads(service_path.read_text(encoding="utf-8"))
            if str(service.get("state", "")).upper() == "STOPPED":
                return None
            value = int(service.get("supervisor_pid") or 0)
            if value > 0:
                return value
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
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


def heartbeat_is_current(status: dict, max_age_seconds: int = 25) -> bool:
    if not isinstance(status, dict):
        return False
    if str(status.get("connection", "")).upper() == "STOPPED":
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



def dashboard_stop_supported(provider: str) -> bool:
    """Return true only when the running feed understands this dashboard's graceful control path."""
    launch_path = FEEDS[provider].get("launch_record")
    if launch_path:
        try:
            launch = json.loads(launch_path.read_text(encoding="utf-8"))
            if int(launch.get("pid") or 0) == (provider_pid(provider) or -1):
                expected = (
                    "dashboard_stop_file_v1" if provider == "Angel One"
                    else "process_group_ctrl_break_v1"
                )
                if launch.get("control_channel") == expected:
                    return True
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    if provider == "m.Stock":
        return False
    service_path = FEEDS[provider].get("service_status")
    if not service_path:
        return False
    try:
        service = json.loads(service_path.read_text(encoding="utf-8"))
        return service.get("control_channel") == "dashboard_stop_file_v1"
    except (OSError, json.JSONDecodeError):
        return False


def connect_provider(provider: str) -> int:
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    status = read_provider_status(provider)
    pid = provider_pid(provider, status)
    if pid_is_running(pid):
        raise RuntimeError(f"{provider} is already running (PID {pid}).")
    if heartbeat_is_current(status):
        raise RuntimeError(
            f"{provider} reports a current feed heartbeat but has no manageable process ID. "
            "To prevent a duplicate socket, this legacy session must be stopped once from its original console."
        )
    runner = FEEDS[provider]["runner"]
    if not runner.is_file():
        raise FileNotFoundError(f"{provider} runner not found: {runner}")
    flags = 0
    if os.name == "nt":
        flags = (
            getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    process = subprocess.Popen(
        [sys.executable, str(runner)],
        cwd=str(ROOT),
        stdin=None,
        creationflags=flags,
    )
    launch_path = FEEDS[provider].get("launch_record")
    if launch_path:
        launch_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = launch_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({
            "provider": provider,
            "pid": int(process.pid),
            "started_at": datetime.now(IST).isoformat(),
            "control_channel": "dashboard_stop_file_v1" if provider == "Angel One" else "process_group_ctrl_break_v1",
            "market_data": "READ_ONLY",
            "broker_order_placement": "DISABLED",
        }), encoding="utf-8")
        temporary.replace(launch_path)
    return int(process.pid)


def stop_provider(provider: str) -> int:
    if provider not in FEEDS:
        raise ValueError(f"Unsupported provider: {provider}")
    status = read_provider_status(provider)
    pid = provider_pid(provider, status)
    if not pid:
        if heartbeat_is_current(status):
            raise RuntimeError(
                f"{provider} is reporting a heartbeat but has no published process ID. "
                "This is a legacy session; its original console is required for the first graceful stop."
            )
        raise RuntimeError(f"No active {provider} process ID is available.")
    if not pid_is_running(pid):
        raise RuntimeError(f"{provider} process {pid} is no longer running; refresh the dashboard.")
    if not dashboard_stop_supported(provider):
        raise RuntimeError(
            f"This {provider} feed is not owned by the dashboard's graceful-stop channel. "
            "Use Ctrl+C in its original PowerShell console for this one-time migration. "
            "No process termination was attempted."
        )
    if provider == "Angel One":
        request_path = SHARED / "angelone_shared" / "dashboard_stop.request"
        request_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = request_path.with_suffix(".request.tmp")
        temporary.write_text(
            json.dumps({"action": "STOP", "supervisor_pid": pid, "requested_at": datetime.now(IST).isoformat()}),
            encoding="utf-8",
        )
        temporary.replace(request_path)
        return pid
    try:
        if os.name == "nt":
            # m.Stock is launched in a dedicated process group; CTRL_BREAK is graceful.
            os.kill(pid, signal.CTRL_BREAK_EVENT)
        else:
            os.kill(pid, signal.SIGINT)
    except OSError as exc:
        raise RuntimeError(
            f"Could not send a graceful stop to {provider} PID {pid}: {exc}. "
            "No force-kill was attempted."
        ) from exc
    return pid
