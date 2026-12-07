"""Run the Angel One feed and local 10:00/10:30 live intraday scans.

Start before the NSE cash session and keep the PC and internet connected.
The 2:30 PM BTST/swing scan remains on its existing daily-history workflow for
now; its live snapshot integration is a separate follow-up.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, time as clock_time
from pathlib import Path
from threading import Thread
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
    today = datetime.now(IST).date().isoformat()
    candle_file = OUTPUT_DIR / f"{today}_5m.csv"
    status_file = OUTPUT_DIR / "feed_status.json"

    token_map, missing = load_universe_token_map()
    universe_size = len(token_map) + len(missing)
    builder = CandleBuilder({token: symbol for symbol, token in token_map.items()})
    state = {"connection": "STARTING", "error": None}
    completed_scans: set[str] = set()

    def set_status(value: str) -> None:
        state["connection"] = value
        print(f"Angel One feed status: {value}", flush=True)

    def stream_worker() -> None:
        try:
            run_nse_cash_stream(token_map, builder.process_tick, set_status)
        except Exception as exc:
            state["error"] = str(exc)
            set_status("FAILED")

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
        "No order APIs are called. Press Ctrl+C to stop.",
        flush=True,
    )

    try:
        while worker.is_alive():
            now = datetime.now(IST)
            if now.time() >= clock_time(15, 40):
                break

            builder.save_csv(candle_file)
            health = builder.status()
            status = {
                **health,
                "connection": state["connection"],
                "error": state["error"],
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
    finally:
        builder.save_csv(candle_file)
        final_status = builder.status()
        final_status.update({
            "connection": "STOPPED",
            "status": "STOPPED",
            "error": state["error"],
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
