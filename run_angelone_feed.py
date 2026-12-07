"""Run the Angel One feed continuously and local 10:00/10:30 live intraday scans.

The read-only connection may be started at any time and remains active until
manually stopped. Live ticks and scans still depend on exchange data/session hours.
The 2:30 PM BTST/swing scan remains on its existing daily-history workflow for
now; its live snapshot integration is a separate follow-up.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from zoneinfo import ZoneInfo

from scanner.live.angelone import load_universe_token_map, run_nse_cash_stream
from scanner.live.candles import CandleBuilder
from scanner.live.scheduler import run_intraday_scan

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "reports" / "angelone_live"
PERSIST_SECONDS = 5
SCAN_SLOTS = {
    "10:00": "INTRADAY_1000",
    "10:30": "INTRADAY_1030",
}


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    session_date = datetime.now(IST).date()
    candle_file = OUTPUT_DIR / f"{session_date.isoformat()}_5m.csv"
    status_file = OUTPUT_DIR / "feed_status.json"

    token_map, missing = load_universe_token_map()
    universe_size = len(token_map) + len(missing)
    builder = CandleBuilder({token: symbol for symbol, token in token_map.items()})
    stop_event = Event()
    state = {
        "connection": "STARTING",
        "error": None,
        "reconnect_attempts": 0,
    }
    completed_scans: set[str] = set()

    def set_status(value: str) -> None:
        state["connection"] = value
        if value == "CONNECTED":
            state["error"] = None
        print(f"Angel One feed status: {value}", flush=True)

    def stream_worker() -> None:
        """Keep the read-only WebSocket alive across SDK retry exhaustion."""
        retry_delay = 5
        while not stop_event.is_set():
            attempt_started = time.monotonic()
            try:
                set_status("CONNECTING" if state["reconnect_attempts"] == 0 else "RECONNECTING")
                run_nse_cash_stream(token_map, builder.process_tick, set_status)
                if stop_event.is_set():
                    break
                state["error"] = (
                    "Angel One WebSocket session ended. "
                    "The runner will attempt a fresh read-only connection."
                )
                set_status("DISCONNECTED")
            except Exception as exc:
                state["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
                set_status("FAILED")

            if stop_event.is_set():
                break

            state["reconnect_attempts"] += 1
            print(
                f"WebSocket reconnect attempt {state['reconnect_attempts']} "
                f"in {retry_delay} seconds.",
                flush=True,
            )
            set_status("RECONNECTING")
            if stop_event.wait(retry_delay):
                break

            # After a stable connection, return to a short first retry delay.
            if time.monotonic() - attempt_started >= 120:
                retry_delay = 5
            else:
                retry_delay = min(retry_delay * 2, 60)

        if not stop_event.is_set():
            set_status("STOPPED")

    worker = Thread(target=stream_worker, name="AngelOneWebSocket", daemon=True)
    worker.start()

    print(
        f"Angel One live feed started: {len(token_map)} mapped NSE EQ instruments "
        f"out of {universe_size} Nifty Total Market symbols; "
        f"unmapped symbols: {len(missing)}.",
        flush=True,
    )
    print(
        "Scheduled live scans: 10:00 AM and 10:30 AM IST. "
        "Read-only automatic reconnect is enabled across market sessions. No order APIs are called. "
        "Press Ctrl+C to stop.",
        flush=True,
    )

    try:
        while not stop_event.is_set():
            now = datetime.now(IST)
            if now.date() != session_date:
                # Preserve the previous session file before switching to the new date.
                builder.save_csv(candle_file)
                session_date = now.date()
                candle_file = OUTPUT_DIR / f"{session_date.isoformat()}_5m.csv"
                completed_scans.clear()
                print(
                    f"New IST date {session_date.isoformat()}; daily scan slots reset.",
                    flush=True,
                )

            builder.save_csv(candle_file)
            health = builder.status(as_of=now)
            connection = state["connection"]
            if connection == "CONNECTED":
                # A socket connection without recent exchange ticks is not healthy.
                if health["status"] == "WAITING_FOR_TICKS":
                    health["status"] = "WAITING_FOR_TICKS"
            elif connection == "RECONNECTING":
                health["status"] = "RECONNECTING"
            elif connection == "FAILED":
                health["status"] = "FAILED"
            elif connection in {"DISCONNECTED", "STOPPED"}:
                health["status"] = connection
            elif connection in {"STARTING", "CONNECTING", "AUTHENTICATED"}:
                health["status"] = "CONNECTING"

            status = {
                **health,
                "connection": connection,
                "error": state["error"],
                "reconnect_attempts": state["reconnect_attempts"],
                "updated_at_ist": now.isoformat(),
                "unmapped_symbols": missing,
                "unmapped_count": len(missing),
                "universe_size": universe_size,
                "mapped_instruments": len(token_map),
                "candle_file": str(candle_file),
                "intraday_scans": sorted(completed_scans),
            }
            temporary = status_file.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(status, indent=2), encoding="utf-8")
            temporary.replace(status_file)

            if now.weekday() < 5:
                for slot, mode in SCAN_SLOTS.items():
                    if mode in completed_scans:
                        continue
                    hour, minute = (int(part) for part in slot.split(":"))
                    scheduled = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
                    delay = (now - scheduled).total_seconds()
                    if 0 <= delay <= 180:
                        run_intraday_scan(
                            builder,
                            universe_size,
                            mode,
                            state["connection"],
                            OUTPUT_DIR,
                        )
                        completed_scans.add(mode)
                    elif delay > 180:
                        print(
                            f"{mode} skipped: its 3-minute execution window was missed.",
                            flush=True,
                        )
                        completed_scans.add(mode)

            time.sleep(PERSIST_SECONDS)
    except KeyboardInterrupt:
        print("Stopping local live feed...", flush=True)
        stop_event.set()
    finally:
        stop_event.set()
        builder.save_csv(candle_file)
        final_status = builder.status(as_of=datetime.now(IST))
        final_status.update({
            "connection": "STOPPED",
            "status": "STOPPED",
            "error": state["error"],
            "reconnect_attempts": state["reconnect_attempts"],
            "updated_at_ist": datetime.now(IST).isoformat(),
            "unmapped_symbols": missing,
            "unmapped_count": len(missing),
            "universe_size": universe_size,
            "mapped_instruments": len(token_map),
            "candle_file": str(candle_file),
            "intraday_scans": sorted(completed_scans),
        })
        status_file.write_text(json.dumps(final_status, indent=2), encoding="utf-8")

    return 0 if state["error"] is None else 1

if __name__ == "__main__":
    raise SystemExit(main())
