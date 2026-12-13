"""Run the independent read-only m.Stock Type A market-data feed.

This feed has its own m.Stock WebSocket and data directory. It does not
replace or share Angel One tokens/sockets. Both providers are kept separate
until the unified source-selection layer validates their symbol/time alignment.
"""
from __future__ import annotations

import csv
import json
import os
import time
from datetime import datetime
from pathlib import Path
from threading import Event, Lock, RLock, Thread
from zoneinfo import ZoneInfo

from scanner.core.downloader import get_nifty50_next50_symbols, get_nifty_total_market_symbols
from scanner.live.candles import CandleBuilder
from scanner.live.mstock_typea import (
    MStockAPIError,
    MStockTypeAClient,
    MStockTypeACredentials,
    build_equity_token_map,
    build_index_futures_tokens,
    build_index_spot_tokens,
)

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parent
LOCAL_DIR = ROOT / "reports" / "mstock_live"
LOCAL_STATUS = LOCAL_DIR / "feed_status.json"
SHARED_DIR = Path.home() / ".trading_intelligence" / "mstock_shared"
SHARED_STATUS = SHARED_DIR / "feed_status.json"
SHARED_TICKS = SHARED_DIR / "latest_ticks.json"
MASTER_CACHE = SHARED_DIR / "scriptmaster.csv"
LOCK_FILE = SHARED_DIR / "feed.lock"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "TradingOS" / "logs"
LOG_FILE = LOG_DIR / "mstock_typea_feed.log"

PERSIST_SECONDS = 1
CANDLE_SAVE_SECONDS = 5
MIN_RETRY_SECONDS = 5
MAX_RETRY_SECONDS = 60
STABLE_CONNECTION_SECONDS = 120
MAX_MASTER_AGE_HOURS = 24


def now_ist() -> datetime:
    return datetime.now(IST)


def feed_health_status(
    connection: str,
    last_tick_ist: str | None,
    now: datetime,
    *,
    stale_after_seconds: int = 120,
) -> str:
    """Distinguish socket state from actual exchange-tick freshness."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Feed health clock must be timezone-aware.")
    state = str(connection).strip().upper()
    if state != "CONNECTED":
        return state or "DISCONNECTED"
    if not last_tick_ist:
        return "WAITING_FOR_TICKS"
    try:
        last_tick = datetime.fromisoformat(str(last_tick_ist))
        if last_tick.tzinfo is None or last_tick.utcoffset() is None:
            return "TIMESTAMP_INVALID"
        age = (now.astimezone(IST) - last_tick.astimezone(IST)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return "TIMESTAMP_INVALID"
    if age < -5:
        return "TIMESTAMP_INVALID"
    return "STALE" if age > stale_after_seconds else "RECEIVING"


def write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
    temporary.replace(path)


def log(message: str) -> None:
    line = f"[{now_ist().isoformat(timespec='seconds')}] {message}"
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def acquire_single_instance_lock():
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


def load_script_master(client: MStockTypeAClient) -> list[dict[str, str]]:
    """Use a daily cache, refreshing from the authenticated official endpoint."""
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    if MASTER_CACHE.is_file():
        age = max(0.0, time.time() - MASTER_CACHE.stat().st_mtime)
        if age <= MAX_MASTER_AGE_HOURS * 3600:
            with MASTER_CACHE.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = [
                    {str(k).strip().lower(): str(v or "").strip() for k, v in row.items()}
                    for row in csv.DictReader(handle)
                ]
            if rows:
                log(f"Using cached m.Stock instrument master ({len(rows)} rows).")
                return rows

    rows = client.get_script_master()
    if not rows:
        raise RuntimeError("m.Stock instrument master returned no instruments.")
    temporary = MASTER_CACHE.with_suffix(".csv.tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(MASTER_CACHE)
    log(f"Downloaded m.Stock instrument master ({len(rows)} rows).")
    return rows


def build_subscriptions(rows: list[dict[str, str]]):
    core = get_nifty50_next50_symbols()
    universe = get_nifty_total_market_symbols()
    if len(core) != 100:
        raise RuntimeError(f"Expected exactly 100 unique NIFTY 50 + NEXT 50 stocks; found {len(core)}.")
    if not set(core).issubset(set(universe)):
        raise RuntimeError("The Nifty Total Market universe does not contain the complete core Nifty 100.")

    equity_map, missing = build_equity_token_map(universe, rows)
    missing_core = sorted(set(core) - set(equity_map))
    if missing_core:
        raise RuntimeError(
            f"m.Stock core Nifty 100 token coverage is incomplete ({100 - len(missing_core)}/100). "
            f"Missing: {', '.join(missing_core[:15])}"
        )
    coverage = len(equity_map) / len(universe)
    if coverage < 0.95:
        raise RuntimeError(
            f"m.Stock maps only {coverage:.1%} of the Nifty Total Market universe; "
            "the feed will not start with insufficient coverage."
        )

    equity_tokens = {token: symbol for symbol, token in equity_map.items()}
    token_to_symbol = dict(equity_tokens)
    index_tokens = build_index_spot_tokens(rows)
    futures_tokens = build_index_futures_tokens(rows, as_of=now_ist().date())
    for label, token in index_tokens.items():
        token_to_symbol[token] = label
    for label, token in futures_tokens.items():
        token_to_symbol[token] = label

    if len(token_to_symbol) != len(equity_map) + len(index_tokens) + len(futures_tokens):
        raise RuntimeError("m.Stock instrument master contains a token collision across the subscription universe.")

    # India VIX is deliberately included only as a spot reference. No VIX futures or options are subscribed.
    if not {"NIFTY", "BANKNIFTY", "SENSEX"}.issubset(index_tokens):
        log("One or more index spot tokens were not present in the m.Stock script master.")
    log(
        f"m.Stock coverage: {len(equity_map)}/{len(universe)} equities ({coverage:.2%}); "
        f"{len(index_tokens)} index spot references; {len(futures_tokens)} supported index futures."
    )
    if missing:
        log(f"Excluded {len(missing)} unmapped equity symbols; examples: {', '.join(missing[:8])}")
    return token_to_symbol, equity_tokens, missing, index_tokens, futures_tokens, len(universe)


def main() -> int:
    SHARED_DIR.mkdir(parents=True, exist_ok=True)
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    lock_handle = acquire_single_instance_lock()
    if lock_handle is None:
        log("An m.Stock feed process already owns the single-instance lock; no second socket will be opened.")
        return 0

    state_lock = RLock()
    stop_event = Event()
    state = {
        "connection": "STARTING",
        "error": None,
        "reconnect_attempts": 0,
        "tick_count": 0,
        "last_tick_ist": None,
        "latest_ticks": {},
    }

    client = None
    builder = None
    equity_tokens: dict[str, str] = {}
    token_to_symbol: dict[str, str] = {}
    index_tokens: dict[str, str] = {}
    futures_tokens: dict[str, str] = {}
    missing: list[str] = []
    universe_size = 0
    last_candle_save = 0.0

    def status_payload() -> dict:
        stamp = now_ist()
        with state_lock:
            health = feed_health_status(
                state["connection"], state["last_tick_ist"], stamp
            )
            return {
                "provider": "MSTOCK_TYPEA",
                "runner_pid": os.getpid(),
                "launcher_pid": os.getppid(),
                "feed_type": "WEBSOCKET_FULL",
                "connection": state["connection"],
                "status": health,
                "error": state["error"],
                "reconnect_attempts": state["reconnect_attempts"],
                "tick_count": state["tick_count"],
                "instruments_with_ticks": len(state["latest_ticks"]),
                "expected_instruments": len(token_to_symbol),
                "subscribed_instruments": len(token_to_symbol),
                "mapped_equity_instruments": len(equity_tokens),
                "mapped_instruments": len(equity_tokens),
                "unmapped_symbols": missing,
                "unmapped_count": len(missing),
                "universe_size": universe_size,
                "index_tokens": index_tokens,
                "futures_tokens": futures_tokens,
                "last_tick_ist": state["last_tick_ist"],
                "updated_at_ist": stamp.isoformat(),
                "shared_feed": False,
                "broker_order_placement": "DISABLED",
                "market_data": "READ_ONLY",
                "shared_feed_dir": str(SHARED_DIR),
                "candle_file": str(LOCAL_DIR / f"{now_ist().date().isoformat()}_5m.csv"),
            }

    # Publish runner ownership before authentication so the dashboard can
    # display STARTING and gracefully stop even while a local OTP is entered.
    initial_status = status_payload()
    write_json_atomic(SHARED_STATUS, initial_status)
    write_json_atomic(LOCAL_STATUS, initial_status)

    def persist_loop() -> None:
        nonlocal last_candle_save
        while not stop_event.wait(PERSIST_SECONDS):
            with state_lock:
                ticks = list(state["latest_ticks"].values())
                sequence = state["tick_count"]
            stamp = now_ist()
            try:
                write_json_atomic(SHARED_TICKS, {
                    "schema_version": 1,
                    "provider": "MSTOCK_TYPEA",
                    "updated_at_ist": stamp.isoformat(),
                    "sequence": sequence,
                    "ticks": ticks,
                })
                payload = status_payload()
                write_json_atomic(SHARED_STATUS, payload)
                write_json_atomic(LOCAL_STATUS, payload)
                if builder is not None and time.monotonic() - last_candle_save >= CANDLE_SAVE_SECONDS:
                    candle_file = LOCAL_DIR / f"{stamp.date().isoformat()}_5m.csv"
                    builder.save_csv(candle_file)
                    last_candle_save = time.monotonic()
            except Exception as exc:
                log(f"Feed persistence warning: {type(exc).__name__}: {str(exc)[:180]}")

    def receive_tick(raw: dict) -> None:
        token = str(raw.get("token", raw.get("instrument_token", ""))).strip()
        symbol = token_to_symbol.get(token)
        if not symbol:
            return
        stamp_text = raw.get("exchange_timestamp_utc")
        stamp = None
        if stamp_text:
            try:
                stamp = datetime.fromisoformat(str(stamp_text)).astimezone(IST)
            except (TypeError, ValueError, OverflowError):
                stamp = None
        received = now_ist()
        tick = {
            "provider": "MSTOCK_TYPEA",
            "token": token,
            "instrument_token": token,
            "segment_id": raw.get("segment_id"),
            "symbol": symbol,
            "mode": raw.get("mode"),
            "last_price": raw.get("last_price"),
            "last_price_raw": raw.get("last_price_raw"),
            "ohlc": raw.get("ohlc"),
            "volume_traded": raw.get("volume_traded"),
            "last_traded_quantity": raw.get("last_traded_quantity"),
            "total_buy_quantity": raw.get("total_buy_quantity"),
            "total_sell_quantity": raw.get("total_sell_quantity"),
            "open_interest_raw": raw.get("open_interest_raw"),
            "open_interest_scaled": raw.get("open_interest_scaled"),
            "depth": raw.get("depth"),
            "exchange_timestamp_utc": stamp_text,
            "exchange_timestamp_ist": stamp.isoformat() if stamp else None,
            "received_at_ist": received.isoformat(),
            "timestamp_quality": "EXCHANGE" if stamp else "RECEIPT_ONLY",
        }
        if builder is not None and token in equity_tokens and stamp is not None:
            raw_price = raw.get("last_price_raw")
            if raw_price is not None:
                builder.process_tick({
                    "token": token,
                    "exchange_timestamp": int(stamp.timestamp() * 1000),
                    "last_traded_price": int(raw_price),
                    "volume_trade_for_the_day": int(raw.get("volume_traded") or 0),
                    "last_traded_quantity": int(raw.get("last_traded_quantity") or 0),
                })
        with state_lock:
            state["latest_ticks"][token] = tick
            state["tick_count"] += 1
            if stamp and (
                state["last_tick_ist"] is None
                or stamp.isoformat() > str(state["last_tick_ist"])
            ):
                state["last_tick_ist"] = stamp.isoformat()

    def set_connection(value: str) -> None:
        with state_lock:
            state["connection"] = value
            if value == "CONNECTED":
                state["error"] = None
        log(f"m.Stock feed status: {value}")

    def set_error(message: str) -> None:
        detail = str(message)
        if client is not None:
            secrets = [
                client.credentials.api_key,
                client.credentials.username,
                client.credentials.password,
                client.session.access_token if client.session else "",
            ]
            for secret in secrets:
                if secret:
                    detail = detail.replace(secret, "[REDACTED]")
        detail = detail[:220]
        with state_lock:
            state["error"] = detail
        log(f"m.Stock feed error: {detail}")

    try:
        credentials = MStockTypeACredentials.from_environment()
        client = MStockTypeAClient(credentials)
        log("Authenticating m.Stock Type A read-only market-data session.")
        client.authenticate()
        log(f"m.Stock authentication completed. Session expires at {client.session.expires_at.isoformat()}.")

        rows = load_script_master(client)
        (
            token_to_symbol,
            equity_tokens,
            missing,
            index_tokens,
            futures_tokens,
            universe_size,
        ) = build_subscriptions(rows)

        builder = CandleBuilder(equity_tokens)
        writer = Thread(target=persist_loop, name="MStockPersistence", daemon=True)
        writer.start()

        retry_delay = MIN_RETRY_SECONDS
        while not stop_event.is_set():
            attempt_started = time.monotonic()
            if client.access_token_expired():
                set_connection("AUTHENTICATING")
                client.authenticate()

            set_connection("CONNECTING" if state["reconnect_attempts"] == 0 else "RECONNECTING")
            try:
                client.run_market_stream(
                    token_to_symbol.keys(),
                    receive_tick,
                    mode="full",
                    on_status=set_connection,
                    on_error=set_error,
                )
            except KeyboardInterrupt:
                raise
            except Exception as exc:
                set_error(f"{type(exc).__name__}: {str(exc)[:200]}")
                set_connection("DISCONNECTED")

            if stop_event.is_set():
                break

            duration = time.monotonic() - attempt_started
            if duration >= STABLE_CONNECTION_SECONDS:
                retry_delay = MIN_RETRY_SECONDS
            else:
                retry_delay = min(max(MIN_RETRY_SECONDS, retry_delay * 2), MAX_RETRY_SECONDS)

            with state_lock:
                state["reconnect_attempts"] += 1
                last_error = str(state["error"] or "")
            auth_error = any(
                word in last_error.lower()
                for word in ("token", "unauthor", "expired", "authentication", "401")
            )
            if client.access_token_expired() or auth_error:
                set_connection("AUTHENTICATING")
                client.authenticate()
                retry_delay = MIN_RETRY_SECONDS

            set_connection("RECONNECTING")
            log(f"m.Stock WebSocket ended; reconnecting in {retry_delay} seconds.")
            if stop_event.wait(retry_delay):
                break

    except KeyboardInterrupt:
        log("m.Stock feed stop requested by operator.")
    except Exception as exc:
        set_error(f"{type(exc).__name__}: {str(exc)[:220]}")
        set_connection("FAILED")
        return_code = 1
    else:
        return_code = 0
    finally:
        stop_event.set()
        if builder is not None:
            try:
                builder.save_csv(LOCAL_DIR / f"{now_ist().date().isoformat()}_5m.csv")
            except Exception as exc:
                log(f"Final candle save warning: {type(exc).__name__}: {str(exc)[:160]}")
        with state_lock:
            state["connection"] = "STOPPED"
        final = status_payload()
        final["connection"] = "STOPPED"
        final["status"] = "STOPPED"
        final["updated_at_ist"] = now_ist().isoformat()
        try:
            write_json_atomic(SHARED_STATUS, final)
            write_json_atomic(LOCAL_STATUS, final)
        except Exception:
            pass
        lock_handle.close()

    return locals().get("return_code", 0)


if __name__ == "__main__":
    raise SystemExit(main())
