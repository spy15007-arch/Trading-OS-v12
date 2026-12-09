"""Generate and lock today's NIFTY, BANKNIFTY and SENSEX pre-open maps."""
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

from market_structure.calendar import regular_session_status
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
            handle.write(rendered + "\n")
    except OSError:
        pass


def main() -> int:
    now = datetime.now(IST)
    if now.weekday() >= 5:
        report({"status": "SKIPPED", "reason": "Weekend; no NSE/BSE session."})
        return 0
    if now.hour > 9 or (now.hour == 9 and now.minute >= 15):
        report({
            "status": "SKIPPED",
            "reason": "Pre-open map generation must start before 09:15 IST.",
            "now_ist": now.isoformat(),
        })
        return 2

    try:
        calendar_status = {
            exchange: regular_session_status(exchange, now.date())
            for exchange in ("NSE", "BSE")
        }
    except Exception as exc:
        report({
            "status": "FAILED",
            "stage": "EXCHANGE_CALENDAR",
            "error": f"{type(exc).__name__}: {exc}",
        })
        return 1

    if not any(item["status"] == "REGULAR_SESSION" for item in calendar_status.values()):
        report({
            "status": "SKIPPED",
            "reason": "No regular NSE/BSE cash-equity session today.",
            "session_date": now.date().isoformat(),
            "calendar": calendar_status,
        })
        return 0

    try:
        instruments = load_instrument_master()
        token_maps = build_index_spot_token_map(instruments)
        api, _, _ = login_read_only()
        # Leave headroom under SmartAPI's documented historical endpoint limit.
        verified_token_symbols = {
            token: symbol
            for exchange_tokens in token_maps.values()
            for token, symbol in exchange_tokens.items()
        }
        client = AngelOneIndexHistoryClient(
            api, token_symbols=verified_token_symbols,
            min_request_interval_seconds=2.1,
        )
        store = MarketMapStore()
    except Exception as exc:
        report({
            "status": "FAILED",
            "stage": "INITIALIZATION",
            "error": f"{type(exc).__name__}: {exc}",
        })
        return 1

    outcomes = {}
    for symbol, (exchange_type, exchange) in INDEX_EXCHANGES.items():
        if calendar_status[exchange]["status"] != "REGULAR_SESSION":
            outcomes[symbol] = {
                "status": "SKIPPED",
                "reason": calendar_status[exchange]["reason"],
            }
            continue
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
    skipped = [symbol for symbol, item in outcomes.items() if item["status"] == "SKIPPED"]
    generated = [symbol for symbol, item in outcomes.items() if item["status"] in {"LOCKED", "ALREADY_LOCKED"}]
    final_status = "FAILED" if failed else "SKIPPED" if not generated else "PARTIAL" if skipped else "COMPLETE"
    report({
        "status": final_status,
        "session_date": now.date().isoformat(),
        "generated_at_ist": now.isoformat(),
        "broker_order_placement": "DISABLED",
        "market_data": "READ_ONLY",
        "calendar": calendar_status,
        "results": outcomes,
    })
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
