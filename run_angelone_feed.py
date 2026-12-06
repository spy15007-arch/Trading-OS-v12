"""Run the Angel One read-only feed locally and persist live 5-minute candles.

Start this process before the NSE cash session. Keep the computer and internet
connected during market hours. Intraday scans are enabled in a subsequent step
after a live feed smoke test confirms token coverage and candle quality.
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

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "reports" / "angelone_live"
PERSIST_SECONDS = 5


def main() -> int:
    output_dir = OUTPUT_DIR
    output_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now(IST).date().isoformat()
    candle_file = output_dir / f"{today}_5m.csv"
    status_file = output_dir / "feed_status.json"

    token_map, missing = load_universe_token_map()
    token_to_symbol = {token: symbol for symbol, token in token_map.items()}
    builder = CandleBuilder(token_to_symbol)
    state = {"connection": "STARTING", "error": None}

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
        f"Angel One live feed started for {len(token_map)} NSE EQ instruments; "
        f"unmapped symbols: {len(missing)}.",
        flush=True,
    )
    print("No order APIs are called. Press Ctrl+C to stop.", flush=True)

    try:
        while worker.is_alive():
            now = datetime.now(IST)
            if now.time() >= clock_time(15, 40):
                break
            builder.save_csv(candle_file)
            status = builder.status()
            status.update({
                "connection": state["connection"],
                "error": state["error"],
                "updated_at_ist": now.isoformat(),
                "unmapped_symbols": missing,
                "unmapped_count": len(missing),
                "candle_file": str(candle_file),
            })
            temporary = status_file.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(status, indent=2), encoding="utf-8")
            temporary.replace(status_file)
            time.sleep(PERSIST_SECONDS)
    except KeyboardInterrupt:
        print("Stopping local live feed...", flush=True)
    finally:
        builder.save_csv(candle_file)
        final_status = builder.status()
        final_status.update({
            "connection": "STOPPED",
            "error": state["error"],
            "updated_at_ist": datetime.now(IST).isoformat(),
            "unmapped_symbols": missing,
            "unmapped_count": len(missing),
            "candle_file": str(candle_file),
        })
        status_file.write_text(json.dumps(final_status, indent=2), encoding="utf-8")

    return 0 if state["error"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
