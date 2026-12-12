"""Pre-open orchestration for immutable per-index daily market maps."""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

from market_structure.engine import build_daily_market_map
from market_structure.history import AngelOneIndexHistoryClient
from market_structure.store import MarketMapAlreadyExists, MarketMapStore

REQUIRED_TIMEFRAMES = ("1d", "4h", "1h", "15m", "5m")
MINIMUM_BARS = {"1d": 20, "4h": 20, "1h": 20, "15m": 20, "5m": 20}
IST = ZoneInfo("Asia/Kolkata")


class MarketMapGenerationError(RuntimeError):
    """Raised when reliable pre-open inputs are not available."""


def generate_preopen_market_map(
    client: AngelOneIndexHistoryClient,
    store: MarketMapStore,
    *,
    symbol: str,
    exchange: str,
    token: str,
    session_date: date,
    generated_at: datetime,
    force_refresh: bool = False,
    clock: Callable[[], datetime] | None = None,
) -> dict[str, Any]:
    """Fetch, validate, calculate and immutably persist one index's daily map.

    Failure is explicit: incomplete or insufficient history never creates a
    partial-looking locked map. A previously stored map is returned unchanged.
    """
    existing = store.load(symbol, session_date)
    if existing is not None:
        return {"status": "ALREADY_LOCKED", "market_map": existing, "path": str(store.path_for(symbol, session_date))}

    frames, sources = client.fetch_timeframes(
        symbol, exchange, token, session_date=session_date,
        as_of=generated_at, force_refresh=force_refresh,
    )
    completion_clock = clock or (lambda: datetime.now(IST))

    def ensure_before_cutoff() -> datetime:
        completion_time = completion_clock()
        if completion_time.tzinfo is None or completion_time.utcoffset() is None:
            raise MarketMapGenerationError("Pre-open completion clock must be timezone-aware.")
        completion_ist = completion_time.astimezone(IST)
        if completion_ist.date() != session_date or completion_ist.time() >= pd.Timestamp("09:15").time():
            raise MarketMapGenerationError(
                "Pre-open map calculation finished at or after 09:15 IST; no map was locked."
            )
        return completion_ist

    ensure_before_cutoff()

    missing = [name for name in REQUIRED_TIMEFRAMES if name not in frames or frames[name] is None or frames[name].empty]
    insufficient = {
        name: len(frames[name]) for name in REQUIRED_TIMEFRAMES
        if name in frames and frames[name] is not None and len(frames[name]) < MINIMUM_BARS[name]
    }
    if missing or insufficient:
        details = []
        if missing:
            details.append("missing timeframes: " + ", ".join(missing))
        if insufficient:
            details.append("insufficient bars: " + ", ".join(f"{k}={v}" for k, v in insufficient.items()))
        raise MarketMapGenerationError("Pre-open map unavailable; " + "; ".join(details))

    finished_at = ensure_before_cutoff()
    market_map = build_daily_market_map(frames, session_date, finished_at)
    market_map["underlying"] = str(symbol).strip().upper()
    market_map["data_sources"] = dict(sources)
    market_map["history_bar_counts"] = {name: len(frames[name]) for name in REQUIRED_TIMEFRAMES}
    # Recheck after calculations, immediately before the immutable write.
    finalized_at = ensure_before_cutoff()
    market_map["generated_at_ist"] = finalized_at.isoformat()
    try:
        path = store.save(symbol, market_map)
    except MarketMapAlreadyExists:
        # Another pre-open worker may have won the atomic create race.
        winner = store.load(symbol, session_date)
        if winner is None:
            raise
        return {
            "status": "ALREADY_LOCKED",
            "market_map": winner,
            "path": str(store.path_for(symbol, session_date)),
        }
    return {"status": "LOCKED", "market_map": market_map, "path": str(path)}
