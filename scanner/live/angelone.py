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
    """Map universe symbols to NSE cash EQ/BE/RR SmartAPI tokens.

    Prefer the regular EQ series, then BE, then RR. If multiple distinct
    tokens exist at the best available priority for a symbol, fail closed
    rather than choosing an arbitrary instrument.
    """
    priorities = {"EQ": 0, "BE": 1, "RR": 2}
    candidates: dict[str, dict[int, set[str]]] = {}

    for item in instruments:
        # Support both OpenAPIScripMaster and quote/search payload field names.
        exchange = str(
            item.get("exchange") or item.get("exch_seg") or ""
        ).upper().strip()
        if exchange not in {"NSE", "NSE_CM"}:
            continue

        trading_symbol = str(
            item.get("tradingsymbol") or item.get("symbol") or ""
        ).upper().strip()
        series = next(
            (suffix for suffix in priorities if trading_symbol.endswith("-" + suffix)),
            None,
        )
        if series is None:
            continue

        instrument_type = str(item.get("instrumenttype") or "").upper().strip()
        if instrument_type not in {"", "EQ", "BE", "RR"}:
            continue

        token = str(item.get("symboltoken") or item.get("token") or "").strip()
        if not token:
            continue

        priority = priorities[series]
        trading_base = trading_symbol[: -(len(series) + 1)]
        name_base = str(item.get("name") or "").upper().strip()
        for base in {trading_base, name_base}:
            if base:
                candidates.setdefault(base, {}).setdefault(priority, set()).add(token)

    by_symbol: dict[str, str] = {}
    for base, priority_map in candidates.items():
        best_priority = min(priority_map)
        best_tokens = priority_map[best_priority]
        if len(best_tokens) == 1:
            by_symbol[base] = next(iter(best_tokens))
        # Ambiguous best-priority token collisions intentionally remain unmapped.

    mapped: dict[str, str] = {}
    missing: list[str] = []
    for symbol in symbols:
        original = str(symbol).upper().strip()
        base = original.removesuffix(".NS")
        token = by_symbol.get(base)
        if token:
            mapped[original] = token
        else:
            missing.append(original)
    return mapped, missing
def load_instrument_master(
    cache_path: str | Path | None = None,
    *,
    max_cache_age_hours: int = 24,
    timeout: tuple[int, int] = (10, 45),
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Load Angel One's public instrument master, refreshing a local cache daily."""
    if not isinstance(force_refresh, bool):
        raise TypeError("force_refresh must be a boolean.")
    cache = Path(cache_path) if cache_path else (
        Path.home() / ".trading_os_v12" / "angelone_scrip_master.json"
    )
    cache.parent.mkdir(parents=True, exist_ok=True)

    if cache.exists() and not force_refresh:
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

    # The universe CSV can change before the daily instrument-master cache does.
    # If any constituents are unmapped, refresh the Angel One master once before
    # publishing exclusions. This prevents a 24-hour-old token map from hiding
    # newly listed or newly tokenised NSE equities.
    if missing:
        refreshed_master = load_instrument_master(
            cache_path=cache_path,
            force_refresh=True,
        )
        refreshed_map, refreshed_missing = build_symbol_token_map(symbols, refreshed_master)
        master = refreshed_master
        token_map, missing = refreshed_map, refreshed_missing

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




def build_index_spot_token_map(
    instruments: list[dict[str, Any]],
) -> dict[int, dict[str, str]]:
    """Resolve the four shared index/volatility spot tokens from the official master."""
    specs = {
        "NIFTY": ({"NSE"}, 1, {"NIFTY", "NIFTY50"}),
        "BANKNIFTY": ({"NSE"}, 1, {"BANKNIFTY", "NIFTYBANK"}),
        "SENSEX": ({"BSE"}, 3, {"SENSEX", "BSESENSEX"}),
        "INDIA VIX": ({"NSE"}, 1, {"INDIAVIX"}),
    }

    def normalize(value: Any) -> str:
        return "".join(character for character in str(value or "").upper() if character.isalnum())

    result: dict[int, dict[str, str]] = {1: {}, 3: {}}
    for label, (exchanges, exchange_type, aliases) in specs.items():
        candidates = []
        for row in instruments:
            exchange = str(row.get("exchange") or row.get("exch_seg") or "").upper().strip()
            if exchange not in exchanges:
                continue
            instrument_type = str(row.get("instrumenttype") or row.get("instrument_type") or "").upper().strip()
            if instrument_type not in {"", "INDEX", "AMXIDX"}:
                continue
            names = {normalize(row.get("name")), normalize(row.get("symbol"))}
            if not names.intersection(aliases):
                continue
            token = str(row.get("symboltoken") or row.get("token") or "").strip()
            if not token.isdigit():
                continue
            symbol = normalize(row.get("symbol"))
            type_rank = 0 if instrument_type == "AMXIDX" else 1
            symbol_rank = 0 if symbol in aliases else 1
            candidates.append((type_rank, symbol_rank, token))
        if not candidates:
            raise RuntimeError(
                f"Could not resolve the {label} spot token from Angel One's instrument master."
            )
        candidates.sort()
        best_rank = candidates[0][:2]
        best = {token for type_rank, symbol_rank, token in candidates
                if (type_rank, symbol_rank) == best_rank}
        if len(best) != 1:
            raise RuntimeError(
                f"Angel One instrument master has ambiguous {label} spot tokens."
            )
        result[exchange_type][best.pop()] = label
    return {exchange: values for exchange, values in result.items() if values}


def _parse_master_expiry(value: Any):
    """Parse Angel One instrument-master expiry strings without guessing dates."""
    text = str(value or "").strip().upper()
    if not text:
        return None
    for fmt in ("%d%b%Y", "%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def build_index_futures_token_map(
    instruments: list[dict[str, Any]],
    *,
    as_of=None,
) -> dict[int, dict[str, str]]:
    """Resolve the nearest unexpired FUTIDX contract for the three supported indices.

    NSE index futures use exchange type 2 and SENSEX futures use BSE FO type 4.
    INDIA VIX is deliberately not included.
    """
    from datetime import date

    cutoff = as_of or date.today()
    if isinstance(cutoff, datetime):
        cutoff = cutoff.date()
    specs = {
        "NIFTY": ({"NFO"}, 2, {"NIFTY", "NIFTY50"}),
        "BANKNIFTY": ({"NFO"}, 2, {"BANKNIFTY", "NIFTYBANK"}),
        "SENSEX": ({"BFO"}, 4, {"SENSEX", "BSESENSEX"}),
    }

    def normalize(value: Any) -> str:
        return "".join(character for character in str(value or "").upper() if character.isalnum())

    result: dict[int, dict[str, str]] = {2: {}, 4: {}}
    for label, (exchanges, exchange_type, aliases) in specs.items():
        candidates: list[tuple[date, str]] = []
        for row in instruments:
            exchange = str(row.get("exchange") or row.get("exch_seg") or "").upper().strip()
            instrument_type = str(row.get("instrumenttype") or row.get("instrument_type") or "").upper().strip()
            if exchange not in exchanges or instrument_type != "FUTIDX":
                continue
            if normalize(row.get("name")) not in aliases:
                continue
            expiry = _parse_master_expiry(row.get("expiry"))
            token = str(row.get("symboltoken") or row.get("token") or "").strip()
            if expiry is None or expiry < cutoff or not token.isdigit():
                continue
            candidates.append((expiry, token))

        if not candidates:
            continue
        nearest_expiry = min(expiry for expiry, _ in candidates)
        nearest_tokens = {token for expiry, token in candidates if expiry == nearest_expiry}
        if len(nearest_tokens) != 1:
            raise RuntimeError(
                f"Angel One instrument master has ambiguous {label} front-month futures tokens "
                f"for {nearest_expiry.isoformat()}."
            )
        token = nearest_tokens.pop()
        result[exchange_type][token] = f"{label} FUTURES"

    return {exchange: values for exchange, values in result.items() if values}


def build_shared_subscription_map(
    stock_token_map: dict[str, str],
    instruments: list[dict[str, Any]],
) -> tuple[dict[int, dict[str, str]], dict[str, str]]:
    """Combine equities, index/VIX spots and three index futures on one Snap Quote socket."""
    shared = {1: {}, 2: {}, 3: {}, 4: {}}
    for symbol, token in stock_token_map.items():
        clean_token = str(token).strip()
        if not clean_token.isdigit():
            raise ValueError(f"Invalid NSE equity token for {symbol}.")
        shared[1][clean_token] = str(symbol)
    index_by_exchange = build_index_spot_token_map(instruments)
    futures_by_exchange = build_index_futures_token_map(instruments)
    for source_map in (index_by_exchange, futures_by_exchange):
        for exchange_type, values in source_map.items():
            for token, label in values.items():
                existing = shared.setdefault(exchange_type, {}).get(token)
                if existing and existing != label:
                    raise RuntimeError(
                        f"Angel One token {token} maps to both {existing} and {label}."
                    )
                shared[exchange_type][token] = label

    total = sum(len(tokens) for tokens in shared.values())
    if total > MAX_WEBSOCKET_SUBSCRIPTIONS:
        raise RuntimeError(
            f"Combined equity/index subscription requires {total} tokens, exceeding "
            f"Angel One's {MAX_WEBSOCKET_SUBSCRIPTIONS}-token WebSocket limit."
        )
    return {exchange: tokens for exchange, tokens in shared.items() if tokens}, {
        token: label for tokens in shared.values() for token, label in tokens.items()
    }


def load_shared_subscription_map(
) -> tuple[dict[int, dict[str, str]], dict[str, str], list[str], dict[str, str]]:
    """Load the Nifty Total Market and four spot instruments for the single shared feed."""
    stock_token_map, missing = load_universe_token_map()
    instruments = load_instrument_master()
    exchange_map, token_labels = build_shared_subscription_map(stock_token_map, instruments)
    index_by_exchange = build_index_spot_token_map(instruments)
    index_tokens = {
        label: token
        for values in index_by_exchange.values()
        for token, label in values.items()
    }
    return exchange_map, stock_token_map, missing, index_tokens


def run_shared_market_stream(
    exchange_token_map: dict[int, dict[str, str]],
    on_tick: Callable[[dict[str, Any]], None],
    on_status: Callable[[str], None] | None = None,
) -> None:
    """Run the one shared read-only Snap Quote WebSocket for equities and index spots."""
    if not exchange_token_map:
        raise ValueError("No shared Angel One instrument tokens were supplied.")
    total = sum(len(values) for values in exchange_token_map.values())
    if total > MAX_WEBSOCKET_SUBSCRIPTIONS:
        raise ValueError("Combined Angel One WebSocket subscription quota exceeded.")

    try:
        from SmartApi.smartWebSocketV2 import SmartWebSocketV2
    except ImportError as exc:
        raise RuntimeError("smartapi-python is not installed in this environment.") from exc

    credentials = AngelOneCredentials.from_environment()
    _, auth_token, feed_token = login_read_only(credentials)
    token_labels = {
        (int(exchange_type), str(token)): str(label)
        for exchange_type, values in exchange_token_map.items()
        for token, label in values.items()
    }
    token_list = [
        {"exchangeType": int(exchange_type), "tokens": list(values)}
        for exchange_type, values in exchange_token_map.items()
        if values
    ]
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
        socket.subscribe("SHARED0001", socket.SNAP_QUOTE, token_list)
        if on_status:
            on_status("CONNECTED")

    def received(wsapp, message):
        if not isinstance(message, dict):
            return
        token = str(message.get("token", "")).strip()
        try:
            exchange_type = int(message.get("exchange_type", message.get("exchangeType")))
        except (TypeError, ValueError):
            exchange_type = next(
                (exchange for exchange, values in exchange_token_map.items() if token in values),
                0,
            )
        label = token_labels.get((exchange_type, token))
        if not label:
            return
        tick = dict(message)
        tick["token"] = token
        tick["exchange_type"] = exchange_type
        tick["symbol"] = label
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
