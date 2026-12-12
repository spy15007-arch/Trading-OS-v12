"""Read-only access to immutable daily index market maps for dashboards.

This module never recalculates or rewrites a map. It exposes the same locked
snapshot contract to independent workspaces and reports missing/corrupt data
explicitly rather than substituting another session or underlying.
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from market_structure.store import InvalidMarketMap, MarketMapStore

IST = ZoneInfo("Asia/Kolkata")
INDEXES = ("NIFTY", "BANKNIFTY", "SENSEX")


def read_market_map_status(
    *,
    session_date: date | None = None,
    root: str | Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Return status and selected reference levels for each supported index."""
    day = session_date or datetime.now(IST).date()
    store = MarketMapStore(root)
    result: dict[str, dict[str, Any]] = {}
    for symbol in INDEXES:
        try:
            snapshot = store.load(symbol, day)
            if snapshot is None:
                result[symbol] = {
                    "underlying": symbol,
                    "session_date": day.isoformat(),
                    "status": "MISSING",
                    "message": "No locked pre-open map exists for this session.",
                }
                continue
            result[symbol] = {
                "underlying": symbol,
                "session_date": day.isoformat(),
                "status": "LOCKED",
                "market_map": snapshot,
                "generated_at_ist": snapshot.get("generated_at_ist"),
                "cpr": snapshot.get("cpr", {}),
                "previous_session": snapshot.get("previous_session", {}),
                "previous_week": snapshot.get("previous_week", {}),
                "zones": snapshot.get("zones", []),
                "elliott_wave": snapshot.get("elliott_wave", {
                    "enabled": False,
                    "timeframes": {},
                    "disclaimer": "No Elliott Wave analysis is present in this locked snapshot.",
                }),
                "timeframes_used": snapshot.get("timeframes_used", []),
                "warnings": snapshot.get("warnings", []),
            }
        except (InvalidMarketMap, OSError, ValueError) as exc:
            result[symbol] = {
                "underlying": symbol,
                "session_date": day.isoformat(),
                "status": "INVALID",
                "message": f"{type(exc).__name__}: {exc}",
            }
    return result
