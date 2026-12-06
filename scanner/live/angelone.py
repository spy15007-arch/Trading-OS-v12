"""Read-only Angel One SmartAPI authentication and NSE cash WebSocket feed.

This module deliberately exposes market-data methods only. It does not place,
modify, or cancel orders.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import requests

INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelone.in/"
    "OpenAPI_File/files/OpenAPIScripMaster.json"
)
MAX_WEBSOCKET_SUBSCRIPTIONS = 1000
NSE_CASH_EXCHANGE_TYPE = 1


@dataclass(frozen=True)
class AngelOneCredentials:
    api_key: str
    client_code: str
    pin: str
    totp_secret: str

    @classmethod
    def from_environment(cls, env_file: str | Path | None = None) -> "AngelOneCredentials":
        """Read credentials from environment or an ignored local .env file."""
        try:
            from dotenv import load_dotenv
        except ImportError as exc:
            raise RuntimeError(
                "python-dotenv is not installed. Install project requirements first."
            ) from exc

        path = Path(env_file) if env_file else Path(__file__).resolve().parents[2] / ".env"
        if path.exists():
            load_dotenv(path, override=False)

        names = {
            "api_key": "ANGELONE_API_KEY",
            "client_code": "ANGELONE_CLIENT_CODE",
            "pin": "ANGELONE_PIN",
            "totp_secret": "ANGELONE_TOTP_SECRET",
        }
        values = {field: os.getenv(env_name, "").strip() for field, env_name in names.items()}
        missing = [env_name for field, env_name in names.items() if not values[field]]
        if missing:
            raise RuntimeError(
                "Missing Angel One local configuration: " + ", ".join(missing)
                + ". Add these values to the project's local .env file. Never paste them into chat."
            )
        return cls(**values)


def build_symbol_token_map(
    symbols: list[str],
    instruments: list[dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    """Map Nifty-universe .NS symbols to NSE cash EQ SmartAPI tokens."""
    by_symbol: dict[str, str] = {}
    for item in instruments:
        # Angel One's public OpenAPIScripMaster uses the raw fields
        # exch_seg, symbol and token. Some quote/search API payloads use
        # exchange, tradingsymbol and symboltoken, so support both shapes.
        exchange = str(item.get("exchange") or item.get("exch_seg") or "").upper().strip()
        if exchange not in {"NSE", "NSE_CM"}:
            continue

        trading_symbol = str(
            item.get("tradingsymbol") or item.get("symbol") or ""
        ).upper().strip()
        # Cash-equity rows in the public master are identified by -EQ.
        # Their instrumenttype is often blank, so do not require EQ there.
        if not trading_symbol.endswith("-EQ"):
            continue

        token = str(item.get("symboltoken") or item.get("token") or "").strip()
        base = str(item.get("name", "")).upper().strip()
        trading_base = trading_symbol.removesuffix("-EQ")
        if base and token:
            by_symbol[base] = token
        # The suffix-stripped symbol also handles index-source naming variants.
        if trading_base and token:
            by_symbol[trading_base] = token

    mapped: dict[str, str] = {}
    missing: list[str] = []
    for symbol in symbols:
        base = str(symbol).upper().strip().removesuffix(".NS")
        token = by_symbol.get(base)
        if token:
            mapped[str(symbol).upper().strip()] = token
        else:
            missing.append(str(symbol).upper().strip())
    return mapped, missing


def load_instrument_master(
    cache_path: str | Path | None = None,
    *,
    max_cache_age_hours: int = 24,
    timeout: tuple[int, int] = (10, 45),
) -> list[dict[str, Any]]:
    """Load Angel One's public instrument master, refreshing a local cache daily."""
    cache = Path(cache_path) if cache_path else (
        Path.home() / ".trading_os_v12" / "angelone_scrip_master.json"
    )
    cache.parent.mkdir(parents=True, exist_ok=True)

    if cache.exists():
        age_seconds = max(0.0, datetime.now(timezone.utc).timestamp() - cache.stat().st_mtime)
        if age_seconds <= max_cache_age_hours * 3600:
            try:
                records = json.loads(cache.read_text(encoding="utf-8"))
                if isinstance(records, list) and records:
                    return records
            except (OSError, json.JSONDecodeError):
                pass

    response = requests.get(INSTRUMENT_MASTER_URL, timeout=timeout)
    response.raise_for_status()
    records = response.json()
    if not isinstance(records, list) or not records:
        raise RuntimeError("Angel One instrument master returned an invalid or empty payload.")

    temporary = cache.with_suffix(cache.suffix + ".tmp")
    temporary.write_text(json.dumps(records), encoding="utf-8")
    temporary.replace(cache)
    return records


def validate_core_universe_coverage(
    core_symbols: list[str],
    token_map: dict[str, str],
) -> None:
    """Require every Nifty 50 + Next 50 stock to have an Angel One token."""
    missing = [
        str(symbol).upper().strip()
        for symbol in core_symbols
        if str(symbol).upper().strip() not in token_map
    ]
    if missing:
        preview = ", ".join(missing[:20])
        raise RuntimeError(
            f"Angel One core Nifty 100 coverage is incomplete: "
            f"{len(core_symbols) - len(missing)}/{len(core_symbols)} mapped. "
            f"Missing core symbols: {preview}"
        )


def load_universe_token_map(
    symbols: list[str] | None = None,
    *,
    minimum_coverage: float = 0.95,
    cache_path: str | Path | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Resolve the 750-stock Nifty Total Market universe and require full core-100 coverage."""
    core_symbols: list[str] = []
    if symbols is None:
        from scanner.core.downloader import (
            get_nifty50_next50_symbols,
            get_nifty_total_market_symbols,
        )
        core_symbols = get_nifty50_next50_symbols()
        if len(core_symbols) != 100:
            raise RuntimeError(
                f"Core Nifty 50 + Next 50 universe must contain exactly 100 unique symbols; "
                f"received {len(core_symbols)}."
            )
        symbols = get_nifty_total_market_symbols()
        expanded_symbols = set(symbols)
        missing_from_expanded = [symbol for symbol in core_symbols if symbol not in expanded_symbols]
        if missing_from_expanded:
            raise RuntimeError(
                "The expanded live universe does not contain all core Nifty 100 symbols: "
                + ", ".join(missing_from_expanded[:20])
            )

    if not symbols:
        raise RuntimeError("The stock universe is empty.")
    if not 0 < minimum_coverage <= 1:
        raise ValueError("minimum_coverage must be in (0, 1].")

    master = load_instrument_master(cache_path=cache_path)
    token_map, missing = build_symbol_token_map(symbols, master)
    if core_symbols:
        validate_core_universe_coverage(core_symbols, token_map)
    coverage = len(token_map) / len(symbols)
    if coverage < minimum_coverage:
        preview = ", ".join(missing[:12])
        raise RuntimeError(
            f"Angel One token coverage is only {coverage:.1%}; "
            f"minimum required is {minimum_coverage:.1%}. Missing: {preview}"
        )
    if len(token_map) > MAX_WEBSOCKET_SUBSCRIPTIONS:
        raise RuntimeError(
            f"{len(token_map)} NSE equity tokens exceed Angel One's "
            f"{MAX_WEBSOCKET_SUBSCRIPTIONS}-subscription WebSocket quota."
        )
    if len(set(token_map.values())) != len(token_map):
        raise RuntimeError("Angel One instrument master contains duplicate tokens in the mapped universe.")
    return token_map, missing


def login_read_only(credentials: AngelOneCredentials | None = None):
    """Create an authenticated SmartAPI session without exposing credentials or tokens."""
    selected = credentials or AngelOneCredentials.from_environment()
    try:
        import pyotp
        from SmartApi import SmartConnect
    except ImportError as exc:
        raise RuntimeError(
            "Angel One SDK dependencies are missing. Install requirements.txt."
        ) from exc

    api = SmartConnect(api_key=selected.api_key)
    otp = pyotp.TOTP(selected.totp_secret).now()
    result = api.generateSession(selected.client_code, selected.pin, otp)
    if not isinstance(result, dict) or result.get("status") is not True:
        message = result.get("message", "Authentication was rejected") if isinstance(result, dict) else "Invalid login response"
        code = result.get("errorcode", "") if isinstance(result, dict) else ""
        raise RuntimeError(f"Angel One login failed: {message} {code}".strip())

    data = result.get("data") or {}
    auth_token = str(data.get("jwtToken") or api.getAccessToken() or "").strip()
    feed_token = str(data.get("feedToken") or api.getfeedToken() or "").strip()
    if not auth_token or not feed_token:
        raise RuntimeError("Angel One login succeeded but returned incomplete feed credentials.")
    if not auth_token.lower().startswith("bearer "):
        auth_token = "Bearer " + auth_token
    return api, auth_token, feed_token


def run_nse_cash_stream(
    token_map: dict[str, str],
    on_tick: Callable[[dict[str, Any]], None],
    on_status: Callable[[str], None] | None = None,
) -> None:
    """Block while streaming NSE equity Snap Quote ticks for the mapped universe."""
    if not token_map:
        raise ValueError("No Angel One instrument tokens were supplied.")
    if len(token_map) > MAX_WEBSOCKET_SUBSCRIPTIONS:
        raise ValueError("Angel One WebSocket token subscription quota exceeded.")

    try:
        from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    except ImportError as exc:
        raise RuntimeError("smartapi-python is not installed in this environment.") from exc

    credentials = AngelOneCredentials.from_environment()
    _, auth_token, feed_token = login_read_only(credentials)
    token_to_symbol = {token: symbol for symbol, token in token_map.items()}
    token_list = [{
        "exchangeType": NSE_CASH_EXCHANGE_TYPE,
        "tokens": list(token_to_symbol),
    }]
    socket = SmartWebSocketV2(
        auth_token,
        credentials.api_key,
        credentials.client_code,
        feed_token,
        max_retry_attempt=5,
        retry_strategy=1,
        retry_delay=5,
        retry_multiplier=2,
        retry_duration=5,
    )

    def opened(wsapp):
        if on_status:
            on_status("CONNECTED")
        socket.subscribe("TRADINGOS501", socket.SNAP_QUOTE, token_list)

    def received(wsapp, message):
        if not isinstance(message, dict):
            return
        token = str(message.get("token", ""))
        symbol = token_to_symbol.get(token)
        if not symbol:
            return
        tick = dict(message)
        tick["symbol"] = symbol
        on_tick(tick)

    def errored(*args):
        if on_status:
            on_status("DISCONNECTED")

    def closed(*args):
        if on_status:
            on_status("DISCONNECTED")

    socket.on_open = opened
    socket.on_data = received
    socket.on_error = errored
    socket.on_close = closed
    if on_status:
        on_status("AUTHENTICATED")
    socket.connect()
