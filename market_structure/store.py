"""Per-index immutable storage for pre-market market-structure snapshots.

Snapshots are stored independently by underlying and session date. A same-day
snapshot is never silently replaced; callers must explicitly inspect/recover
a failed generation rather than allowing a live refresh to repaint the map.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date, datetime, time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SUPPORTED_UNDERLYINGS = frozenset({"NIFTY", "BANKNIFTY", "SENSEX"})


class MarketMapStoreError(RuntimeError):
    """Base error for market-map persistence failures."""


class MarketMapAlreadyExists(MarketMapStoreError):
    """Raised when a locked map already exists for the underlying/session."""


class InvalidMarketMap(MarketMapStoreError):
    """Raised when a map fails its persistence contract."""


def _validate_symbol(symbol: str) -> str:
    value = str(symbol).strip().upper()
    if value not in SUPPORTED_UNDERLYINGS:
        raise ValueError(f"Unsupported index underlying: {value}")
    return value


def validate_market_map(
    market_map: dict[str, Any],
    session_date: date | str | None = None,
    underlying: str | None = None,
) -> date:
    if not isinstance(market_map, dict):
        raise InvalidMarketMap("Market map must be a JSON object.")
    try:
        day = date.fromisoformat(str(market_map["session_date"]))
        generated = datetime.fromisoformat(str(market_map["generated_at_ist"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidMarketMap("Market map has invalid session_date/generated_at_ist.") from exc
    if generated.tzinfo is None or generated.utcoffset() is None:
        raise InvalidMarketMap("Market map generation timestamp must be timezone-aware.")
    generated = generated.astimezone(IST)
    if generated.date() != day or generated.time() >= time(9, 15):
        raise InvalidMarketMap("Map must be generated on its session date before 09:15 IST.")
    if underlying is not None and str(market_map.get("underlying", "")).strip().upper() != _validate_symbol(underlying):
        raise InvalidMarketMap("Map underlying does not match its storage path.")
    if market_map.get("locked_for_session") is not True:
        raise InvalidMarketMap("Only locked-for-session maps may be persisted.")
    if not isinstance(market_map.get("cpr"), dict) or not isinstance(market_map.get("previous_session"), dict):
        raise InvalidMarketMap("Map is missing required CPR/previous-session data.")
    if session_date is not None:
        expected = date.fromisoformat(str(session_date))
        if day != expected:
            raise InvalidMarketMap("Map session date does not match requested storage date.")
    return day


class MarketMapStore:
    """Immutable, per-index daily snapshot store with explicit freshness checks."""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else (
            Path.home() / ".trading_intelligence" / "market_structure"
        )

    def path_for(self, symbol: str, session_date: date | str) -> Path:
        underlying = _validate_symbol(symbol)
        day = date.fromisoformat(str(session_date))
        return self.root / underlying / f"{day.isoformat()}.json"

    def save(self, symbol: str, market_map: dict[str, Any]) -> Path:
        underlying = _validate_symbol(symbol)
        day = validate_market_map(market_map, underlying=underlying)
        destination = self.path_for(underlying, day)
        destination.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": 1,
            "underlying": underlying,
            "session_date": day.isoformat(),
            "market_map": market_map,
        }
        encoded = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
        # O_EXCL makes the no-overwrite guarantee atomic across competing workers.
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        try:
            descriptor = os.open(destination, flags, 0o600)
        except FileExistsError as exc:
            raise MarketMapAlreadyExists(
                f"A locked {underlying} market map already exists for {day.isoformat()}."
            ) from exc
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            try:
                destination.unlink(missing_ok=True)
            finally:
                raise
        return destination

    def load(self, symbol: str, session_date: date | str) -> dict[str, Any] | None:
        underlying = _validate_symbol(symbol)
        path = self.path_for(underlying, session_date)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidMarketMap(f"Cannot read market-map snapshot: {path.name}") from exc
        if (
            not isinstance(payload, dict)
            or payload.get("schema_version") != 1
            or payload.get("underlying") != underlying
            or payload.get("session_date") != date.fromisoformat(str(session_date)).isoformat()
        ):
            raise InvalidMarketMap("Stored market-map envelope does not match its path.")
        market_map = payload.get("market_map")
        validate_market_map(market_map, session_date, underlying)
        return market_map

    def status(self, symbol: str, session_date: date | str) -> dict[str, Any]:
        underlying = _validate_symbol(symbol)
        day = date.fromisoformat(str(session_date))
        path = self.path_for(underlying, day)
        if not path.is_file():
            return {
                "underlying": underlying, "session_date": day.isoformat(),
                "status": "MISSING", "path": str(path),
            }
        market_map = self.load(underlying, day)
        return {
            "underlying": underlying, "session_date": day.isoformat(),
            "status": "LOCKED", "path": str(path),
            "generated_at_ist": market_map["generated_at_ist"],
            "timeframes_used": market_map.get("timeframes_used", []),
            "warnings": market_map.get("warnings", []),
        }
