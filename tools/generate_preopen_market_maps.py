"""Generate and lock today's NIFTY, BANKNIFTY and SENSEX pre-open maps.

This one-shot task uses the existing local Angel One .env credentials and
read-only SmartAPI historical candles. It never requests quotes or order APIs.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_structure.history import AngelOneIndexHistoryClient
from market_structure.service import generate_preopen_market_map
from market_structure.store import MarketMapStore
from scanner.live.angelone import (
    build_index_spot_token_map,
    load_instrument_master,
    login_read_only,
)

IST = ZoneInfo("Asia/Kolkata")
INDEX_EXCHANGES = {"NIFTY": (1, "NSE"), "BANKNIFTY": (1, "NSE"), "SENSEX": (3, "BSE")}


def report(payload: dict) -> None:
    rendered = json.dumps(payload, indent=2)
    print(rendered)
    log_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TradingOS" / "logs"
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"preopen_market_maps_{datetime.now(IST).date().isoformat()}.log"
        with log_file.open("a", encoding="utf-8") as handle:
            handle.write(rendered + "\\n")
    except OSError:
        pass


def main() -> int:
    now = datetime.now(IST)
    if now.weekday() >= 5:
        report({"status": "SKIPPED", "reason": "Weekend; no NSE/BSE session."})
        return 0
    if now.hour > 9 or (now.hour == 9 and now.minute >= 15):
        print(json.dumps({
            "status": "SKIPPED",
            "reason": "Pre-open map generation must start before 09:15 IST.",
            "now_ist": now.isoformat(),
        }))
        return 2

    try:
        instruments = load_instrument_master()
        token_maps = build_index_spot_token_map(instruments)
        api, _, _ = login_read_only()
        client = AngelOneIndexHistoryClient(api, min_request_interval_seconds=2.1)
        store = MarketMapStore()
    except Exception as exc:
        print(json.dumps({
            "status": "FAILED",
            "stage": "INITIALIZATION",
            "error": f"{type(exc).__name__}: {exc}",
        }))
        return 1

    outcomes = {}
    for symbol, (exchange_type, exchange) in INDEX_EXCHANGES.items():
        token = token_maps.get(exchange_type, {}).get(symbol)
        if not token:
            outcomes[symbol] = {
                "status": "FAILED",
                "error": "Index token could not be resolved from Angel One's instrument master.",
            }
            continue
        try:
            result = generate_preopen_market_map(
                client, store,
                symbol=symbol,
                exchange=exchange,
                token=token,
                session_date=now.date(),
                generated_at=now,
            )
            outcomes[symbol] = {
                "status": result["status"],
                "path": result["path"],
                "timeframes": result["market_map"].get("timeframes_used", []),
                "bar_counts": result["market_map"].get("history_bar_counts", {}),
            }
        except Exception as exc:
            outcomes[symbol] = {
                "status": "FAILED",
                "error": f"{type(exc).__name__}: {exc}",
            }

    failed = [symbol for symbol, item in outcomes.items() if item["status"] == "FAILED"]
    print(json.dumps({
        "status": "FAILED" if failed else "COMPLETE",
        "session_date": now.date().isoformat(),
        "generated_at_ist": now.isoformat(),
        "broker_order_placement": "DISABLED",
        "market_data": "READ_ONLY",
        "results": outcomes,
    }, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
