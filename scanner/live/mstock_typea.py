"""Read-only m.Stock Type A client and market-data packet decoder.

This module deliberately exposes authentication, instrument-master, quote,
historical-candle and market-data WebSocket methods only. It contains no
order-placement, modification, cancellation or position-conversion methods.
"""
from __future__ import annotations

import csv
import getpass
import io
import os
import struct
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

import requests

API_ROOT = "https://api.mstock.trade"
WEBSOCKET_ROOT = "wss://ws.mstock.trade"
API_VERSION = "1"
HISTORICAL_INTERVALS = {
    "minute", "day", "3minute", "5minute", "10minute",
    "15minute", "30minute", "60minute",
}
SUPPORTED_EXCHANGES = {"NSE", "NFO", "BSE", "BFO"}
PRICE_DIVISOR = 100.0
MSTOCK_EPOCH = datetime(1980, 1, 1, tzinfo=timezone.utc)
IST = ZoneInfo("Asia/Kolkata")


class MStockAPIError(RuntimeError):
    """Sanitized error returned by the m.Stock Type A API."""


@dataclass(frozen=True)
class MStockTypeACredentials:
    api_key: str
    username: str = ""
    password: str = ""
    auth_mode: str = "SMS"

    @classmethod
    def from_environment(
        cls, env_file: str | Path | None = None
    ) -> "MStockTypeACredentials":
        try:
            from dotenv import load_dotenv
        except ImportError as exc:
            raise RuntimeError("python-dotenv is required for local .env configuration.") from exc

        path = Path(env_file) if env_file else Path(__file__).resolve().parents[2] / ".env"
        if path.is_file():
            load_dotenv(path, override=False)

        values = {
            "api_key": os.getenv("MSTOCK_API_KEY", "").strip(),
            "username": os.getenv("MSTOCK_USERNAME", "").strip(),
            "password": os.getenv("MSTOCK_PASSWORD", "").strip(),
            "auth_mode": os.getenv("MSTOCK_AUTH_MODE", "SMS").strip().upper(),
        }
        if values["auth_mode"] not in {"SMS", "TOTP"}:
            raise RuntimeError("MSTOCK_AUTH_MODE must be SMS or TOTP.")
        missing = ["api_key"] if not values["api_key"] else []
        if values["auth_mode"] == "SMS":
            missing.extend(name for name in ("username", "password") if not values[name])
        if missing:
            raise RuntimeError(
                "Missing local m.Stock Type A configuration: "
                + ", ".join("MSTOCK_" + name.upper() for name in missing)
                + ". Configure these locally; never paste credentials into chat."
            )
        return cls(**values)


@dataclass(frozen=True)
class MStockSession:
    access_token: str
    expires_at: datetime
    user_id: str = ""


def _api_payload(response: requests.Response, context: str) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MStockAPIError(
            f"m.Stock {context} returned HTTP {response.status_code} with a non-JSON response."
        ) from exc

    if not isinstance(payload, dict):
        raise MStockAPIError(f"m.Stock {context} returned an unexpected response format.")

    status = str(payload.get("status", "")).strip().lower()
    if response.status_code >= 400 or status in {"error", "false", "failed"}:
        message = str(payload.get("message") or payload.get("error") or "Request rejected")
        error_type = str(payload.get("error_type") or payload.get("errorcode") or "")
        if error_type.lower() == "apikeyexception" or response.status_code == 403:
            raise MStockAPIError(
                "m.Stock rejected the API key (HTTP 403, APIKeyException). "
                "The key may be invalid or expired, or the Trading API subscription may be suspended. "
                "Check the API key status in the m.Stock Trading APIs portal."
            )
        raise MStockAPIError(
            f"m.Stock {context} failed (HTTP {response.status_code}"
            + (f", {error_type}" if error_type else "")
            + f"): {message[:240]}"
        )
    if status not in {"success", "true", ""} and payload.get("data") is None:
        raise MStockAPIError(f"m.Stock {context} returned an unrecognised status.")
    return payload


def _expiry_date(value: Any) -> date | None:
    text = str(value or "").strip().upper()
    if not text:
        return None
    for fmt in ("%d%b%Y", "%d-%b-%Y", "%Y-%m-%d", "%d-%m-%Y", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _norm(value: Any) -> str:
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def build_equity_token_map(
    symbols: Iterable[str],
    instruments: Iterable[dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    """Map .NS scanner symbols to m.Stock NSE cash-EQ instrument tokens."""
    rows_by_symbol: dict[str, set[str]] = {}
    for row in instruments:
        exchange = str(row.get("exchange") or "").strip().upper()
        segment = str(row.get("segment") or "").strip().upper()
        instrument_type = str(row.get("instrument_type") or row.get("instrumenttype") or "").strip().upper()
        if exchange not in {"NSE", "NSE_CM"}:
            continue
        if instrument_type not in {"EQ", "EQUITY"} and segment not in {"EQ", "NSE_EQ", "NSE-CM"}:
            continue

        trading_symbol = str(row.get("tradingsymbol") or row.get("symbol") or "").strip().upper()
        base = trading_symbol.removesuffix("-EQ").removesuffix(".NS")
        token = str(row.get("instrument_token") or row.get("symboltoken") or "").strip()
        if not base or not token or not token.isdigit():
            continue
        rows_by_symbol.setdefault(_norm(base), set()).add(token)

    mapped: dict[str, str] = {}
    missing: list[str] = []
    for original in symbols:
        display = str(original).strip().upper()
        base = display.removesuffix(".NS").removesuffix("-EQ")
        candidates = rows_by_symbol.get(_norm(base), set())
        if len(candidates) == 1:
            mapped[display] = next(iter(candidates))
        else:
            missing.append(display)
    return mapped, missing


def build_index_spot_tokens(
    instruments: Iterable[dict[str, Any]],
) -> dict[str, str]:
    """Resolve only NIFTY, BANK NIFTY, SENSEX and India VIX spot tokens."""
    aliases = {
        "NIFTY": {"NIFTY", "NIFTY50", "NIFTY50INDEX", "NIFTY50PR"},
        "BANKNIFTY": {"BANKNIFTY", "NIFTYBANK", "NIFTYBANKINDEX"},
        "SENSEX": {"SENSEX", "BSESENSEX"},
        "INDIA VIX": {"INDIAVIX", "INDIAVOLATILITYINDEX"},
    }
    candidates: dict[str, set[str]] = {key: set() for key in aliases}
    for row in instruments:
        exchange = str(row.get("exchange") or "").strip().upper()
        instrument_type = str(row.get("instrument_type") or row.get("instrumenttype") or "").strip().upper()
        segment = str(row.get("segment") or "").strip().upper()
        if instrument_type not in {"INDEX", "INDICES", "AMXIDX"} and segment not in {"INDEX", "INDICES"}:
            continue
        if exchange not in {"NSE", "BSE"}:
            continue
        token = str(row.get("instrument_token") or row.get("symboltoken") or "").strip()
        if not token.isdigit():
            continue
        names = {
            _norm(row.get("name")),
            _norm(row.get("tradingsymbol")),
            _norm(row.get("symbol")),
        }
        for label, variants in aliases.items():
            if names.intersection(variants):
                candidates[label].add(token)

    result: dict[str, str] = {}
    for label, tokens in candidates.items():
        if len(tokens) == 1:
            result[label] = next(iter(tokens))
        elif len(tokens) > 1:
            raise MStockAPIError(f"m.Stock instrument master has ambiguous {label} spot tokens.")
    return result


def build_index_futures_tokens(
    instruments: Iterable[dict[str, Any]],
    *,
    as_of: date | None = None,
) -> dict[str, str]:
    """Resolve nearest unexpired NIFTY, BANKNIFTY and SENSEX futures; never VIX futures."""
    cutoff = as_of or date.today()
    aliases = {
        "NIFTY FUTURES": {"NIFTY", "NIFTY50"},
        "BANKNIFTY FUTURES": {"BANKNIFTY", "NIFTYBANK"},
        "SENSEX FUTURES": {"SENSEX", "BSESENSEX"},
    }
    candidates: dict[str, list[tuple[date, str]]] = {key: [] for key in aliases}
    for row in instruments:
        exchange = str(row.get("exchange") or "").strip().upper()
        instrument_type = str(row.get("instrument_type") or row.get("instrumenttype") or "").strip().upper()
        if instrument_type != "FUTIDX" or exchange not in {"NFO", "BFO"}:
            continue
        expiry = _expiry_date(row.get("expiry"))
        token = str(row.get("instrument_token") or row.get("symboltoken") or "").strip()
        if expiry is None or expiry < cutoff or not token.isdigit():
            continue
        names = {
            _norm(row.get("name")),
            _norm(row.get("underlying")),
            _norm(row.get("tradingsymbol")),
            _norm(row.get("symbol")),
        }
        for label, variants in aliases.items():
            if names.intersection(variants):
                candidates[label].append((expiry, token))

    resolved: dict[str, str] = {}
    for label, rows in candidates.items():
        if not rows:
            continue
        nearest_expiry = min(expiry for expiry, _ in rows)
        tokens = {token for expiry, token in rows if expiry == nearest_expiry}
        if len(tokens) != 1:
            raise MStockAPIError(
                f"m.Stock instrument master has ambiguous {label} tokens for {nearest_expiry}."
            )
        resolved[label] = next(iter(tokens))
    return resolved


def _timestamp_from_mstock_epoch(raw_seconds: int) -> str | None:
    if raw_seconds <= 0:
        return None
    try:
        stamp = MSTOCK_EPOCH + timedelta(seconds=int(raw_seconds))
        return stamp.astimezone(timezone.utc).isoformat()
    except (OverflowError, ValueError):
        return None


def _u16(packet: bytes, offset: int) -> int:
    return struct.unpack_from(">H", packet, offset)[0]


def _u32(packet: bytes, offset: int) -> int:
    return struct.unpack_from(">I", packet, offset)[0]


def _parse_quote_packet(packet: bytes) -> dict[str, Any] | None:
    length = len(packet)
    if length < 8:
        return None

    token = _u32(packet, 0)
    result: dict[str, Any] = {
        "instrument_token": token,
        "token": str(token),
        "segment_id": token & 0xFF,
        "packet_length": length,
        "last_price_raw": _u32(packet, 4),
        "last_price": _u32(packet, 4) / PRICE_DIVISOR,
    }

    if length == 8:
        result["mode"] = "ltp"
        return result

    if length in {28, 32, 48}:
        result["mode"] = "index"
        result["ohlc"] = {
            "high": _u32(packet, 8) / PRICE_DIVISOR,
            "low": _u32(packet, 12) / PRICE_DIVISOR,
            "open": _u32(packet, 16) / PRICE_DIVISOR,
            "close": _u32(packet, 20) / PRICE_DIVISOR,
        }
        if length >= 32:
            result["exchange_timestamp_utc"] = _timestamp_from_mstock_epoch(_u32(packet, 28))
        if length == 48:
            result["last_traded_timestamp_utc"] = _timestamp_from_mstock_epoch(_u32(packet, 24))
            result["upper_circuit"] = _u32(packet, 32) / PRICE_DIVISOR
            result["lower_circuit"] = _u32(packet, 36) / PRICE_DIVISOR
            result["week_52_high"] = _u32(packet, 40) / PRICE_DIVISOR
            result["week_52_low"] = _u32(packet, 44) / PRICE_DIVISOR
        return result

    if length not in {44, 184, 200}:
        return None

    result["mode"] = "full" if length in {184, 200} else "quote"
    result.update({
        "last_traded_quantity": _u32(packet, 8),
        "average_traded_price": _u32(packet, 12) / PRICE_DIVISOR,
        "volume_traded": _u32(packet, 16),
        "total_buy_quantity": _u32(packet, 20),
        "total_sell_quantity": _u32(packet, 24),
        "ohlc": {
            "open": _u32(packet, 28) / PRICE_DIVISOR,
            "high": _u32(packet, 32) / PRICE_DIVISOR,
            "low": _u32(packet, 36) / PRICE_DIVISOR,
            "close": _u32(packet, 40) / PRICE_DIVISOR,
        },
    })
    if length in {184, 200}:
        result["last_traded_timestamp_utc"] = _timestamp_from_mstock_epoch(_u32(packet, 44))
        result["open_interest_raw"] = _u32(packet, 48)
        result["open_interest_scaled"] = _u32(packet, 48) / PRICE_DIVISOR
        result["open_interest_high_raw"] = _u32(packet, 52)
        result["open_interest_low_raw"] = _u32(packet, 56)
        result["exchange_timestamp_utc"] = _timestamp_from_mstock_epoch(_u32(packet, 60))
        bids: list[dict[str, int | float]] = []
        asks: list[dict[str, int | float]] = []
        for level in range(10):
            offset = 64 + level * 12
            if offset + 12 > min(length, 184):
                break
            item = {
                "quantity": _u32(packet, offset),
                "price": _u32(packet, offset + 4) / PRICE_DIVISOR,
                "orders": _u16(packet, offset + 8),
            }
            (bids if level < 5 else asks).append(item)
        result["depth"] = {"bid": bids, "ask": asks}
    if length == 200:
        result["upper_circuit"] = _u32(packet, 184) / PRICE_DIVISOR
        result["lower_circuit"] = _u32(packet, 188) / PRICE_DIVISOR
        result["week_52_high"] = _u32(packet, 192) / PRICE_DIVISOR
        result["week_52_low"] = _u32(packet, 196) / PRICE_DIVISOR
    return result


def parse_mstock_binary_frame(payload: bytes | bytearray | memoryview) -> list[dict[str, Any]]:
    """Decode an m.Stock Type A binary frame into normalized quote dictionaries."""
    frame = bytes(payload)
    if len(frame) < 4:
        return []
    packet_count = _u16(frame, 0)
    if packet_count <= 0 or packet_count > 2000:
        raise MStockAPIError("m.Stock WebSocket frame has an invalid packet count.")

    offset = 2
    parsed: list[dict[str, Any]] = []
    for _ in range(packet_count):
        if offset + 2 > len(frame):
            raise MStockAPIError("m.Stock WebSocket frame ended before a packet length.")
        packet_length = _u16(frame, offset)
        offset += 2
        if packet_length < 8 or offset + packet_length > len(frame):
            raise MStockAPIError("m.Stock WebSocket frame contains an invalid packet length.")
        packet = frame[offset : offset + packet_length]
        offset += packet_length
        tick = _parse_quote_packet(packet)
        if tick is not None:
            parsed.append(tick)

    if offset != len(frame):
        raise MStockAPIError("m.Stock WebSocket frame contains unexpected trailing bytes.")
    return parsed


class MStockTypeAClient:
    """Minimal Type A HTTP/WebSocket client with a market-data-only surface."""

    def __init__(
        self,
        credentials: MStockTypeACredentials,
        *,
        api_root: str = API_ROOT,
        websocket_root: str = WEBSOCKET_ROOT,
        timeout: tuple[int, int] = (5, 25),
        http_session: requests.Session | None = None,
    ):
        self.credentials = credentials
        self.api_root = api_root.rstrip("/")
        self.websocket_root = websocket_root
        self.timeout = timeout
        self.http = http_session or requests.Session()
        self.session: MStockSession | None = None

    def _post_form(self, route: str, data: dict[str, str], context: str) -> dict[str, Any]:
        response = self.http.post(
            f"{self.api_root}/openapi/typea/{route.lstrip('/')}",
            data=data,
            headers={
                "X-Mirae-Version": API_VERSION,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=self.timeout,
        )
        return _api_payload(response, context)

    def _get(self, route: str, *, params: Any = None, context: str) -> requests.Response:
        if self.session is None:
            raise MStockAPIError("m.Stock session is not authenticated.")
        response = self.http.get(
            f"{self.api_root}/openapi/typea/{route.lstrip('/')}",
            params=params,
            headers={
                "X-Mirae-Version": API_VERSION,
                "Authorization": f"token {self.credentials.api_key}:{self.session.access_token}",
            },
            timeout=self.timeout,
        )
        if response.status_code == 401 or response.status_code == 403:
            try:
                detail = response.json().get("message", "Session or API key rejected")
            except (ValueError, AttributeError):
                detail = "Session or API key rejected"
            raise MStockAPIError(f"m.Stock {context} authentication failed: {str(detail)[:200]}")
        response.raise_for_status()
        return response

    @staticmethod
    def _extract_access_token(payload: dict[str, Any]) -> tuple[str, str]:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise MStockAPIError("m.Stock authentication succeeded without a session payload.")
        token = str(data.get("access_token") or data.get("jwtToken") or "").strip()
        if not token:
            raise MStockAPIError("m.Stock authentication response did not contain an access token.")
        user_id = str(data.get("user_id") or data.get("cid") or "")
        return token, user_id

    def authenticate(self, otp_provider: Callable[[], str] | None = None) -> MStockSession:
        """Authenticate using a current TOTP or SMS OTP; never store a rotating code."""
        if self.credentials.auth_mode == "TOTP":
            provider = otp_provider or (
                lambda: getpass.getpass("Enter current 6-digit m.Stock TOTP (from your authenticator): ")
            )
            payload = None
            for attempt in range(3):
                otp = str(provider()).strip()
                if len(otp) != 6 or not otp.isdigit():
                    raise MStockAPIError("Enter the current six-digit TOTP shown by your authenticator.")
                try:
                    payload = self._post_form(
                        "session/verifytotp",
                        {"api_key": self.credentials.api_key, "totp": otp},
                        "TOTP verification",
                    )
                    break
                except MStockAPIError as exc:
                    detail = str(exc).lower()
                    retryable_bad_totp = (
                        "http 400" in detail
                        and any(
                            phrase in detail
                            for phrase in (
                                "please enter correct totp",
                                "incorrect totp",
                                "invalid totp",
                                "expired totp",
                            )
                        )
                    )
                    if attempt == 2 or not retryable_bad_totp:
                        raise
                    print("That TOTP was rejected or expired. Enter the latest six-digit code.")
            if payload is None:
                raise MStockAPIError("m.Stock TOTP verification did not return a session.")
        else:
            login_payload = self._post_form(
                "connect/login",
                {"username": self.credentials.username, "password": self.credentials.password},
                "login",
            )
            if str(login_payload.get("status", "")).lower() != "success":
                raise MStockAPIError("m.Stock login did not confirm success; check local credentials.")
            provider = otp_provider or (lambda: getpass.getpass("Enter the m.Stock SMS OTP: "))
            otp = str(provider()).strip()
            if not otp or not otp.isdigit():
                raise MStockAPIError("A numeric m.Stock SMS OTP is required.")
            payload = self._post_form(
                "session/token",
                {
                    "api_key": self.credentials.api_key,
                    "request_token": otp,
                    "checksum": "L",
                },
                "session generation",
            )

        token, user_id = self._extract_access_token(payload)
        now = datetime.now(IST)
        midnight = datetime.combine(now.date() + timedelta(days=1), time.min, tzinfo=IST)
        expires_at = min(now + timedelta(hours=12), midnight)
        self.session = MStockSession(token, expires_at, user_id)
        return self.session

    def access_token_expired(self, *, now: datetime | None = None) -> bool:
        if self.session is None:
            return True
        current = now or datetime.now(timezone.utc)
        return current.astimezone(timezone.utc) >= self.session.expires_at

    def websocket_url(self) -> str:
        if self.session is None:
            raise MStockAPIError("m.Stock session is not authenticated.")
        query = urlencode({
            "API_KEY": self.credentials.api_key,
            "ACCESS_TOKEN": self.session.access_token,
        })
        return f"{self.websocket_root}?{query}"

    def get_script_master(self) -> list[dict[str, str]]:
        """Fetch the authenticated Type A CSV instrument master."""
        response = self._get(
            "instruments/scriptmaster",
            context="instrument master",
        )
        text = response.content.decode("utf-8-sig", errors="replace")
        if not text.strip():
            raise MStockAPIError("m.Stock returned an empty script master.")
        try:
            rows = list(csv.DictReader(io.StringIO(text)))
        except csv.Error as exc:
            raise MStockAPIError("m.Stock script master CSV could not be parsed.") from exc
        required = {"instrument_token", "tradingsymbol", "exchange"}
        if not rows or not required.issubset({str(key).strip().lower() for key in rows[0]}):
            # Preserve original header casing but reject an unexpected schema.
            headers = {str(key).strip().lower() for key in rows[0]} if rows else set()
            if not required.issubset(headers):
                raise MStockAPIError("m.Stock script master did not contain the expected columns.")
        normalized = []
        for row in rows:
            normalized.append({str(k).strip().lower(): str(v or "").strip() for k, v in row.items()})
        return normalized

    def get_ltp(self, exchange_symbols: Iterable[str]) -> dict[str, Any]:
        values = [str(item).strip() for item in exchange_symbols if str(item).strip()]
        if not values:
            return {}
        response = self._get(
            "instruments/quote/ltp",
            params=[("i", item) for item in values],
            context="LTP quote",
        )
        payload = _api_payload(response, "LTP quote")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def get_ohlc(self, exchange_symbols: Iterable[str]) -> dict[str, Any]:
        values = [str(item).strip() for item in exchange_symbols if str(item).strip()]
        if not values:
            return {}
        response = self._get(
            "instruments/quote/ohlc",
            params=[("i", item) for item in values],
            context="OHLC quote",
        )
        payload = _api_payload(response, "OHLC quote")
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    def get_historical_candles(
        self,
        exchange: str,
        instrument_token: str | int,
        interval: str,
        from_datetime: str,
        to_datetime: str,
    ) -> list[list[Any]]:
        exchange_value = str(exchange).strip().upper()
        token = str(instrument_token).strip()
        interval_value = str(interval).strip().lower()
        if exchange_value not in SUPPORTED_EXCHANGES:
            raise ValueError(f"Unsupported m.Stock exchange: {exchange_value}")
        if not token.isdigit():
            raise ValueError("m.Stock instrument token must be numeric.")
        if interval_value not in HISTORICAL_INTERVALS:
            raise ValueError(f"Unsupported m.Stock historical interval: {interval_value}")
        route = (
            f"instruments/historical/{quote(exchange_value)}/"
            f"{quote(token)}/{quote(interval_value)}"
        )
        response = self._get(
            route,
            params={"from": from_datetime, "to": to_datetime},
            context="historical candles",
        )
        payload = _api_payload(response, "historical candles")
        data = payload.get("data")
        candles = data.get("candles") if isinstance(data, dict) else None
        if not isinstance(candles, list):
            raise MStockAPIError("m.Stock historical response did not contain a candles array.")
        return candles

    def run_market_stream(
        self,
        instrument_tokens: Iterable[str | int],
        on_tick: Callable[[dict[str, Any]], None],
        *,
        mode: str = "full",
        on_status: Callable[[str], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        """Run the Type A quote WebSocket until it closes or raises."""
        if self.session is None:
            raise MStockAPIError("Authenticate m.Stock before starting its market-data stream.")
        mode_value = str(mode).strip().lower()
        if mode_value not in {"ltp", "quote", "full"}:
            raise ValueError("m.Stock stream mode must be ltp, quote or full.")
        tokens = sorted({int(str(item).strip()) for item in instrument_tokens})
        if not tokens:
            raise ValueError("No m.Stock instrument tokens were supplied.")

        try:
            import websocket
        except ImportError as exc:
            raise RuntimeError("websocket-client is required for m.Stock streaming.") from exc

        access_token = self.session.access_token

        def opened(wsapp):
            wsapp.send(f"LOGIN:{access_token}")
            wsapp.send(__import__("json").dumps({"a": "subscribe", "v": tokens}))
            wsapp.send(__import__("json").dumps({"a": "mode", "v": [mode_value, tokens]}))
            if on_status:
                on_status("CONNECTED")

        def received(wsapp, message):
            if isinstance(message, (bytes, bytearray, memoryview)):
                for tick in parse_mstock_binary_frame(message):
                    on_tick(tick)
                return
            if isinstance(message, str):
                try:
                    import json
                    payload = json.loads(message)
                except ValueError:
                    return
                if isinstance(payload, dict) and payload.get("type") == "error":
                    detail = str(payload.get("data") or "m.Stock WebSocket error")
                    if on_error:
                        on_error(detail[:240])
                    if on_status:
                        on_status("DISCONNECTED")
                    try:
                        wsapp.close()
                    except Exception:
                        pass

        def failed(wsapp, error):
            detail = f"{type(error).__name__}: {str(error)[:220]}"
            secrets = [
                self.credentials.api_key,
                self.credentials.username,
                self.credentials.password,
                access_token,
            ]
            for secret in secrets:
                if secret:
                    detail = detail.replace(secret, "[REDACTED]")
            if on_error:
                on_error(detail)
            if on_status:
                on_status("DISCONNECTED")

        def closed(wsapp, close_status_code, close_message):
            if on_status:
                on_status("DISCONNECTED")

        socket = websocket.WebSocketApp(
            self.websocket_url(),
            on_open=opened,
            on_message=received,
            on_error=failed,
            on_close=closed,
        )
        socket.run_forever(ping_interval=20, ping_timeout=10, ping_payload="ping")


def load_cached_script_master(path: str | Path) -> list[dict[str, str]]:
    """Load a previously downloaded CSV master; cache is public instrument metadata."""
    source = Path(path)
    if not source.is_file():
        return []
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        return [
            {str(k).strip().lower(): str(v or "").strip() for k, v in row.items()}
            for row in csv.DictReader(handle)
        ]
