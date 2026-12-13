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
from threading import Event, Lock, Thread
from zoneinfo import ZoneInfo

from scanner.live.angelone import load_shared_subscription_map, run_shared_market_stream
from scanner.live.candles import CandleBuilder, supported_index_spot_tokens
from scanner.live.scheduler import run_intraday_scan

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "reports" / "angelone_live"
PERSIST_SECONDS = 1
SAVE_CANDLES_SECONDS = 5
SHARED_DIR = Path.home() / ".trading_intelligence" / "angelone_shared"
SHARED_STATUS_FILE = SHARED_DIR / "feed_status.json"
SHARED_TICKS_FILE = SHARED_DIR / "latest_ticks.json"
SHARED_FUTURES_HISTORY_FILE = SHARED_DIR / "futures_history.json"


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)
SCAN_SLOTS = {
    "10:00": "INTRADAY_1000",
    "10:30": "INTRADAY_1030",
}


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    session_date = datetime.now(IST).date()
    candle_file = OUTPUT_DIR / f"{session_date.isoformat()}_5m.csv"
    status_file = OUTPUT_DIR / "feed_status.json"
    index_candle_file = OUTPUT_DIR / f"index_{session_date.isoformat()}_5m.csv"

    exchange_token_map, stock_token_map, missing, index_tokens = load_shared_subscription_map()
    futures_tokens = {
        label: token
        for values in exchange_token_map.values()
        for token, label in values.items()
        if str(label).endswith(" FUTURES")
    }
    stock_token_to_symbol = {token: symbol for symbol, token in stock_token_map.items()}
    token_to_symbol = {
        (exchange_type, token): symbol
        for exchange_type, values in exchange_token_map.items()
        for token, symbol in values.items()
    }
    token_exchange_by_id = {
        token: exchange_type
        for exchange_type, values in exchange_token_map.items()
        for token in values
    }
    total_subscriptions = sum(len(values) for values in exchange_token_map.values())
    universe_size = len(stock_token_map) + len(missing)
    builder = CandleBuilder(stock_token_to_symbol)
    index_spot_token_to_symbol = supported_index_spot_tokens(exchange_token_map)
    index_candle_builder = CandleBuilder(index_spot_token_to_symbol)
    latest_ticks: dict[str, dict] = {}
    futures_history: dict[str, list[dict]] = {label: [] for label in futures_tokens}
    # Restore only this session's history for the exact currently selected futures tokens.
    try:
        saved_history = json.loads(SHARED_FUTURES_HISTORY_FILE.read_text(encoding="utf-8"))
        saved_contracts = saved_history.get("contracts", {}) if isinstance(saved_history, dict) else {}
        for label, records in saved_contracts.items():
            active_token = futures_tokens.get(label)
            if not active_token or not isinstance(records, list):
                continue
            futures_history[label] = [
                item for item in records
                if isinstance(item, dict)
                and str(item.get("token", "")) == str(active_token)
                and str(item.get("bucket_start_ist", "")).startswith(session_date.isoformat())
            ][-3000:]
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    tick_lock = Lock()
    shared_tick_count = 0
    last_shared_tick_ist = None
    last_candle_save = 0.0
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

    def receive_tick(message: dict) -> None:
        nonlocal shared_tick_count, last_shared_tick_ist
        token = str(message.get("token", "")).strip()
        try:
            exchange_type = int(message.get("exchange_type", token_exchange_by_id.get(token, 0)))
        except (TypeError, ValueError):
            exchange_type = token_exchange_by_id.get(token, 0)
        symbol = token_to_symbol.get((exchange_type, token))
        if not symbol:
            return
        tick = dict(message)
        tick["token"] = token
        tick["exchange_type"] = exchange_type
        tick["symbol"] = symbol
        tick["received_at"] = datetime.now(IST).isoformat()
        if token in stock_token_to_symbol:
            builder.process_tick(tick)
        if token in index_spot_token_to_symbol:
            index_candle_builder.process_tick(tick)
        stamp_ms = tick.get("exchange_timestamp")
        try:
            stamp = datetime.fromtimestamp(int(stamp_ms) / 1000.0, tz=IST)
        except (TypeError, ValueError, OSError, OverflowError):
            stamp = None
        key = f"{exchange_type}:{token}"
        with tick_lock:
            latest_ticks[key] = tick
            shared_tick_count += 1
            if stamp is not None and (last_shared_tick_ist is None or stamp > last_shared_tick_ist):
                last_shared_tick_ist = stamp

            # Keep one rolling 5-minute observation per front-month index future.
            # SmartAPI binary prices are in paise; OI is an integer contract count.
            if symbol in futures_tokens and stamp is not None:
                try:
                    price = float(tick.get("last_traded_price")) / 100.0
                    open_interest = int(tick.get("open_interest"))
                except (TypeError, ValueError):
                    price = 0.0
                    open_interest = -1
                if price > 0 and open_interest >= 0:
                    bucket_id = int(stamp.timestamp() // 300)
                    bucket_start = datetime.fromtimestamp(bucket_id * 300, tz=IST)
                    observation = {
                        "symbol": symbol,
                        "token": token,
                        "bucket_id": bucket_id,
                        "bucket_start_ist": bucket_start.isoformat(),
                        "exchange_timestamp_ms": int(stamp_ms),
                        "ltp": round(price, 4),
                        "open_interest": open_interest,
                        "volume_trade_for_the_day": int(tick.get("volume_trade_for_the_day") or 0),
                    }
                    history = futures_history.setdefault(symbol, [])
                    if history and history[-1].get("bucket_id") == bucket_id and history[-1].get("token") == token:
                        history[-1] = observation
                    else:
                        history.append(observation)
                        del history[:-3000]

    def persist_shared_ticks(now: datetime) -> None:
        with tick_lock:
            snapshot = {
                "schema_version": 1,
                "updated_at_ist": now.isoformat(),
                "sequence": shared_tick_count,
                "ticks": list(latest_ticks.values()),
            }
            futures_snapshot = {
                label: list(records)
                for label, records in futures_history.items()
            }
        write_json_atomic(SHARED_TICKS_FILE, snapshot)
        write_json_atomic(
            SHARED_FUTURES_HISTORY_FILE,
            {
                "schema_version": 1,
                "updated_at_ist": now.isoformat(),
                "interval_minutes": 5,
                "contracts": futures_snapshot,
            },
        )

    def stream_worker() -> None:
        """Keep the single shared read-only WebSocket alive across SDK retry exhaustion."""
        retry_delay = 5
        while not stop_event.is_set():
            attempt_started = time.monotonic()
            try:
                set_status("CONNECTING" if state["reconnect_attempts"] == 0 else "RECONNECTING")
                run_shared_market_stream(exchange_token_map, receive_tick, set_status)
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
        f"SHARED Angel One feed started: {len(stock_token_map)} mapped NSE EQ instruments "
        f"out of {universe_size} Nifty Total Market symbols, plus "
        f"{len(index_tokens)} index/VIX spot instruments and "
        f"{len(futures_tokens)} front-month index futures; "
        f"{total_subscriptions} total tokens on ONE WebSocket; "
        f"unmapped equities: {len(missing)}.",
        flush=True,
    )
    print(
        "Scheduled live scans: 10:00 AM and 10:30 AM IST. "
        "All three dashboards consume this shared read-only feed. Automatic reconnect is enabled. "
        "No order APIs are called. "
        "Press Ctrl+C to stop.",
        flush=True,
    )

    try:
        while not stop_event.is_set():
            now = datetime.now(IST)
            if now.date() != session_date:
                # Preserve the previous session file before switching to the new date.
                builder.save_csv(candle_file, completed_before=now)
                index_candle_builder.save_csv(index_candle_file)
                session_date = now.date()
                candle_file = OUTPUT_DIR / f"{session_date.isoformat()}_5m.csv"
                index_candle_file = OUTPUT_DIR / f"index_{session_date.isoformat()}_5m.csv"
                completed_scans.clear()
                print(
                    f"New IST date {session_date.isoformat()}; daily scan slots reset.",
                    flush=True,
                )

            monotonic_now = time.monotonic()
            if monotonic_now - last_candle_save >= SAVE_CANDLES_SECONDS:
                builder.save_csv(candle_file, completed_before=now)
                index_candle_builder.save_csv(index_candle_file, completed_before=now)
                last_candle_save = monotonic_now
            persist_shared_ticks(now)
            health = builder.status(as_of=now)
            connection = state["connection"]
            with tick_lock:
                shared_count = shared_tick_count
                latest_count = len(latest_ticks)
                latest_exchange_tick = last_shared_tick_ist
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

            last_tick_age = (
                (now - latest_exchange_tick).total_seconds()
                if latest_exchange_tick is not None else None
            )
            if connection == "CONNECTED":
                if last_tick_age is None:
                    overall_health = "WAITING_FOR_TICKS"
                elif last_tick_age > 120:
                    overall_health = "STALE"
                else:
                    overall_health = "RECEIVING"
            elif connection in {"STARTING", "CONNECTING", "AUTHENTICATED"}:
                overall_health = "CONNECTING"
            else:
                overall_health = connection

            status = {
                **health,
                "status": overall_health,
                "equity_status": health["status"],
                "connection": connection,
                "error": state["error"],
                "reconnect_attempts": state["reconnect_attempts"],
                "updated_at_ist": now.isoformat(),
                "last_tick_ist": latest_exchange_tick.isoformat() if latest_exchange_tick else None,
                "tick_count": shared_count,
                "instruments_with_ticks": latest_count,
                "expected_instruments": total_subscriptions,
                "subscribed_instruments": total_subscriptions,
                "mapped_equity_instruments": len(stock_token_map),
                "unmapped_symbols": missing,
                "unmapped_count": len(missing),
                "universe_size": universe_size,
                "mapped_instruments": len(stock_token_map),
                "index_tokens": index_tokens,
                "index_spot_tokens": {symbol: token for token, symbol in index_spot_token_to_symbol.items()},
                "futures_tokens": futures_tokens,
                "futures_history_file": str(SHARED_FUTURES_HISTORY_FILE),
                "feed_scope": "NIFTY_TOTAL_MARKET_PLUS_NIFTY_BANKNIFTY_SENSEX_INDIA_VIX_AND_INDEX_FUTURES",
                "shared_feed": True,
                "shared_feed_dir": str(SHARED_DIR),
                "candle_file": str(candle_file),
                "index_candle_file": str(index_candle_file),
                "index_candle_interval_minutes": 5,
                "intraday_scans": sorted(completed_scans),
            }
            write_json_atomic(status_file, status)
            write_json_atomic(SHARED_STATUS_FILE, status)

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
        builder.save_csv(candle_file, completed_before=datetime.now(IST))
        index_candle_builder.save_csv(index_candle_file)
        final_status = builder.status(as_of=datetime.now(IST))
        final_status.update({
            "connection": "STOPPED",
            "status": "STOPPED",
            "error": state["error"],
            "reconnect_attempts": state["reconnect_attempts"],
            "updated_at_ist": datetime.now(IST).isoformat(),
            "last_tick_ist": last_shared_tick_ist.isoformat() if last_shared_tick_ist else None,
            "tick_count": shared_tick_count,
            "instruments_with_ticks": len(latest_ticks),
            "expected_instruments": total_subscriptions,
            "subscribed_instruments": total_subscriptions,
            "mapped_instruments": len(stock_token_map),
            "index_tokens": index_tokens,
            "index_spot_tokens": {symbol: token for token, symbol in index_spot_token_to_symbol.items()},
            "futures_tokens": futures_tokens,
            "futures_history_file": str(SHARED_FUTURES_HISTORY_FILE),
            "shared_feed": True,
            "shared_feed_dir": str(SHARED_DIR),
            "unmapped_symbols": missing,
            "unmapped_count": len(missing),
            "universe_size": universe_size,
            "mapped_instruments": len(stock_token_map),
            "candle_file": str(candle_file),
            "index_candle_file": str(index_candle_file),
            "index_candle_interval_minutes": 5,
            "index_candle_status": index_candle_builder.status(as_of=datetime.now(IST)),
            "intraday_scans": sorted(completed_scans),
        })
        write_json_atomic(status_file, final_status)
        write_json_atomic(SHARED_STATUS_FILE, final_status)

    return 0 if state["error"] is None else 1

if __name__ == "__main__":
    raise SystemExit(main())
