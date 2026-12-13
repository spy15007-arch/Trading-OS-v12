"""Single-instance supervisor for the read-only Angel One shared feed.

The supervisor owns exactly one feed-worker child, restarts it after an unexpected
exit, and recycles a connected-but-stale worker during NSE cash-market hours.
No order APIs are used.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime, time as clock_time
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
WORKER = ROOT / "run_angelone_feed_worker.py"
IST = ZoneInfo("Asia/Kolkata")
SHARED_DIR = Path.home() / ".trading_intelligence" / "angelone_shared"
SHARED_STATUS = SHARED_DIR / "feed_status.json"
LOCAL_STATUS = ROOT / "reports" / "angelone_live" / "feed_status.json"
LOCK_FILE = SHARED_DIR / "feed_supervisor.lock"
SERVICE_STATUS = SHARED_DIR / "supervisor_status.json"
STOP_REQUEST = SHARED_DIR / "dashboard_stop.request"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TradingOS" / "logs"
LOG_FILE = LOG_DIR / "angelone_feed_supervisor.log"

MIN_RESTART_DELAY_SECONDS = 5
MAX_RESTART_DELAY_SECONDS = 60
STABLE_RUN_SECONDS = 120
STALE_TICK_SECONDS = 120
WORKER_HEARTBEAT_TIMEOUT_SECONDS = 180
INITIAL_STARTUP_GRACE_SECONDS = 240
POLL_SECONDS = 1


def now_ist() -> datetime:
    return datetime.now(IST)


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def log(message: str) -> None:
    stamp = now_ist().isoformat(timespec="seconds")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def acquire_single_instance_lock():
    """Hold an OS file lock for the supervisor lifetime; never delete the lock file."""
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    handle = LOCK_FILE.open("a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


def is_cash_market_session(now: datetime) -> bool:
    local = now.astimezone(IST)
    return (
        local.weekday() < 5
        and clock_time(9, 15) <= local.time().replace(tzinfo=None) <= clock_time(15, 30)
    )


def calculate_restart_delay(current_delay: int, run_seconds: float) -> int:
    """Back off repeated fast failures; reset after a stable two-minute run."""
    if run_seconds >= STABLE_RUN_SECONDS:
        return MIN_RESTART_DELAY_SECONDS
    return min(max(MIN_RESTART_DELAY_SECONDS, current_delay * 2), MAX_RESTART_DELAY_SECONDS)


def stale_worker_reason(
    status: dict,
    now: datetime,
    worker_started_monotonic: float,
    monotonic_now: float,
    worker_started_at: datetime,
) -> str | None:
    """Return a reason to recycle a stuck worker; never apply tick rules off-session."""
    if not is_cash_market_session(now):
        return None

    connection = str(status.get("connection", "")).upper()
    if connection == "CONNECTED":
        stamp_text = status.get("last_tick_ist")
        if stamp_text:
            try:
                stamp = datetime.fromisoformat(str(stamp_text))
                if stamp.tzinfo is None:
                    stamp = stamp.replace(tzinfo=IST)
                stamp = stamp.astimezone(IST)
                current_now = now.astimezone(IST)
                worker_start = worker_started_at.astimezone(IST)
                if stamp.date() == current_now.date() and stamp >= worker_start:
                    age = (current_now - stamp).total_seconds()
                    if age > STALE_TICK_SECONDS:
                        return f"No exchange ticks for {int(age)} seconds during NSE cash hours."
            except (TypeError, ValueError, OverflowError):
                pass

    heartbeat_text = status.get("updated_at_ist")
    if heartbeat_text:
        try:
            heartbeat = datetime.fromisoformat(str(heartbeat_text))
            if heartbeat.tzinfo is None:
                heartbeat = heartbeat.replace(tzinfo=IST)
            heartbeat_age = (now.astimezone(IST) - heartbeat.astimezone(IST)).total_seconds()
            if (
                heartbeat_age > WORKER_HEARTBEAT_TIMEOUT_SECONDS
                and monotonic_now - worker_started_monotonic > INITIAL_STARTUP_GRACE_SECONDS
            ):
                return f"Feed worker heartbeat stopped for {int(heartbeat_age)} seconds."
        except (TypeError, ValueError, OverflowError):
            pass
    return None


def publish_feed_state(connection: str, error: str | None, restart_count: int, worker_pid: int | None) -> None:
    """Keep the dashboard heartbeat truthful while a worker is being restarted."""
    stamp = now_ist().isoformat()
    for path in (SHARED_STATUS, LOCAL_STATUS):
        payload = read_json(path)
        payload.update({
            "connection": connection,
            "status": connection,
            "equity_status": connection,
            "error": error,
            "updated_at_ist": stamp,
            "supervisor_pid": os.getpid(),
            "worker_pid": worker_pid,
            "supervisor_restart_count": restart_count,
            "shared_feed": True,
            "provider": payload.get("provider", "ANGELONE_SMARTAPI"),
            "feed_type": payload.get("feed_type", "WEBSOCKET_SNAP_QUOTE"),
        })
        write_json_atomic(path, payload)


def publish_service_state(state: str, restart_count: int, worker_pid: int | None, detail: str | None = None) -> None:
    write_json_atomic(SERVICE_STATUS, {
        "state": state,
        "supervisor_pid": os.getpid(),
        "worker_pid": worker_pid,
        "restart_count": restart_count,
        "updated_at_ist": now_ist().isoformat(),
        "detail": detail,
        "log_file": str(LOG_FILE),
        "control_channel": "dashboard_stop_file_v1",
        "broker_order_placement": "DISABLED",
        "market_data": "READ_ONLY",
    })


def touch_connecting_heartbeat() -> None:
    """Keep startup/retry visible while the supervisor is waiting for the worker."""
    stamp = now_ist().isoformat()
    for path in (SHARED_STATUS, LOCAL_STATUS):
        payload = read_json(path)
        connection = str(payload.get("connection", "")).upper()
        if connection in {"STARTING", "CONNECTING", "AUTHENTICATED", "RECONNECTING"}:
            payload["updated_at_ist"] = stamp
            payload["supervisor_pid"] = os.getpid()
            write_json_atomic(path, payload)


def stop_worker(worker: subprocess.Popen, reason: str) -> None:
    if worker.poll() is not None:
        return
    log(f"Requesting feed worker shutdown: {reason}")
    try:
        if os.name == "nt":
            worker.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            worker.send_signal(signal.SIGINT)
        worker.wait(timeout=8)
        return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        worker.terminate()
        worker.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        try:
            worker.kill()
            worker.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass


def dashboard_stop_requested() -> bool:
    """Consume a stop request addressed to this supervisor PID."""
    if not STOP_REQUEST.is_file():
        return False
    try:
        request = read_json(STOP_REQUEST)
        target_pid = int(request.get("supervisor_pid") or 0)
    except (TypeError, ValueError):
        target_pid = 0
    if target_pid != os.getpid():
        # Remove stale/malformed requests so they cannot affect a later session.
        try:
            STOP_REQUEST.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    try:
        STOP_REQUEST.unlink(missing_ok=True)
    except OSError:
        pass
    return str(request.get("action", "")).upper() == "STOP"


def wait_before_restart(seconds: int, restart_count: int, detail: str) -> bool:
    """Keep the dashboard heartbeat current during backoff and allow a clean stop."""
    for _ in range(max(0, seconds)):
        if dashboard_stop_requested():
            return False
        try:
            time.sleep(1)
        except KeyboardInterrupt:
            return False
        publish_feed_state("RECONNECTING", detail, restart_count, None)
        publish_service_state("RESTARTING", restart_count, None, detail)
    return True


def main() -> int:
    if not WORKER.is_file():
        raise FileNotFoundError(f"Angel One feed worker not found: {WORKER}")

    lock_handle = acquire_single_instance_lock()
    if lock_handle is None:
        log("Another shared-feed supervisor already owns the single-instance lock; exiting without opening a second socket.")
        return 0

    worker: subprocess.Popen | None = None
    restart_count = 0
    restart_delay = MIN_RESTART_DELAY_SECONDS
    try:
        log("Read-only Angel One feed supervisor started. One worker/socket maximum.")
        while True:
            worker_started = time.monotonic()
            worker_started_ist = now_ist()
            stop_reason = None
            exit_code = None

            publish_feed_state(
                "CONNECTING" if restart_count == 0 else "RECONNECTING",
                None if restart_count == 0 else "Feed worker is being restarted by the supervisor.",
                restart_count,
                None,
            )
            publish_service_state("STARTING" if restart_count == 0 else "RESTARTING", restart_count, None)

            try:
                with LOG_FILE.open("a", encoding="utf-8") as worker_log:
                    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
                    worker = subprocess.Popen(
                        [sys.executable, str(WORKER)],
                        cwd=str(ROOT),
                        stdin=subprocess.DEVNULL,
                        stdout=worker_log,
                        stderr=subprocess.STDOUT,
                        creationflags=flags,
                    )
                    log(f"Feed worker started (PID {worker.pid}). Log: {LOG_FILE}")
                    publish_service_state("RUNNING", restart_count, worker.pid)

                    while True:
                        if dashboard_stop_requested():
                            log("Dashboard requested a graceful Angel One feed stop.")
                            publish_service_state(
                                "STOPPING", restart_count, worker.pid,
                                "Graceful worker shutdown requested from Trading OS dashboard.",
                            )
                            try:
                                if worker.poll() is None:
                                    if os.name == "nt":
                                        worker.send_signal(signal.CTRL_BREAK_EVENT)
                                    else:
                                        worker.send_signal(signal.SIGINT)
                            except OSError as exc:
                                log(f"Could not signal feed worker for graceful shutdown: {exc}")

                            # Never force-terminate or kill the worker for a dashboard Stop.
                            # Keep reporting STOPPING until the owned worker exits naturally.
                            while worker.poll() is None:
                                publish_service_state(
                                    "STOPPING", restart_count, worker.pid,
                                    "Waiting for graceful WebSocket/client shutdown; no force-kill will be used.",
                                )
                                time.sleep(POLL_SECONDS)

                            publish_feed_state("STOPPED", None, restart_count, None)
                            publish_service_state("STOPPED", restart_count, None, "Stopped from Trading OS dashboard.")
                            return 0
                        exit_code = worker.poll()
                        if exit_code is not None:
                            break

                        current_status = read_json(SHARED_STATUS)
                        touch_connecting_heartbeat()
                        reason = stale_worker_reason(
                            current_status,
                            now_ist(),
                            worker_started,
                            time.monotonic(),
                            worker_started_ist,
                        )
                        if reason:
                            stop_reason = reason
                            stop_worker(worker, reason)
                            exit_code = worker.poll()
                            break

                        publish_service_state("RUNNING", restart_count, worker.pid)
                        time.sleep(POLL_SECONDS)

            except KeyboardInterrupt:
                log("Stop requested by operator.")
                if worker is not None:
                    stop_worker(worker, "operator requested stop")
                publish_feed_state("STOPPED", None, restart_count, None)
                publish_service_state("STOPPED", restart_count, None, "Stopped by operator.")
                return 0

            except Exception as exc:
                stop_reason = f"Supervisor/worker launch error: {type(exc).__name__}: {str(exc)[:250]}"
                log(stop_reason)
                traceback.print_exc()
                if worker is not None:
                    stop_worker(worker, "supervisor exception")

            run_seconds = time.monotonic() - worker_started
            if run_seconds >= STABLE_RUN_SECONDS:
                restart_delay = MIN_RESTART_DELAY_SECONDS
            else:
                restart_delay = calculate_restart_delay(restart_delay, run_seconds)

            restart_count += 1
            if stop_reason is None:
                stop_reason = f"Feed worker exited with code {exit_code}."
            detail = f"{stop_reason} Restart {restart_count} in {restart_delay} seconds."
            log(detail)
            publish_feed_state("RECONNECTING", detail, restart_count, None)
            publish_service_state("RESTARTING", restart_count, None, detail)

            if not wait_before_restart(restart_delay, restart_count, detail):
                log("Stop requested during restart delay.")
                publish_feed_state("STOPPED", None, restart_count, None)
                publish_service_state("STOPPED", restart_count, None, "Stopped by operator.")
                return 0

    finally:
        try:
            publish_service_state("STOPPED", restart_count, None)
        except Exception:
            pass
        lock_handle.close()


if __name__ == "__main__":
    raise SystemExit(main())
