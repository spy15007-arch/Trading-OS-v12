"""Fail-closed intraday momentum engine for live 5-minute NSE cash candles."""
from __future__ import annotations

from datetime import datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

IST = ZoneInfo("Asia/Kolkata")
REQUIRED = {"symbol", "timestamp", "open", "high", "low", "close", "volume", "tick_count", "last_tick_ist", "volume_quality"}


def _number(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if np.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def evaluate_intraday_stock(
    symbol: str,
    frame: pd.DataFrame,
    *,
    as_of: datetime,
    stale_after_seconds: int = 180,
) -> tuple[dict | None, str, dict | None]:
    """Evaluate one stock using only completed, same-session 5-minute candles.

    Returns (candidate, diagnostic_reason, optional_event_alert). Events such as
    large moves and failed breakouts are watch-only and never become entries.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("Intraday evaluation time must be timezone-aware.")
    current = as_of.astimezone(IST)
    if frame is None or frame.empty or not REQUIRED.issubset(frame.columns):
        return None, "MISSING_INTRADAY_CANDLE_FIELDS", None

    data = frame.copy()
    data["timestamp"] = pd.to_datetime(data["timestamp"], errors="coerce", utc=True).dt.tz_convert(IST)
    data["last_tick_ist"] = pd.to_datetime(data["last_tick_ist"], errors="coerce", utc=True).dt.tz_convert(IST)
    data["tick_count"] = pd.to_numeric(data["tick_count"], errors="coerce")
    data["volume_quality"] = data["volume_quality"].astype(str)
    for column in ("open", "high", "low", "close", "volume"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.dropna(subset=["timestamp", "last_tick_ist", "open", "high", "low", "close", "volume"])
    data = data[data["timestamp"].dt.date.eq(current.date())]
    data = data[data["timestamp"] + pd.Timedelta(minutes=5) <= current]
    data = data.sort_values("timestamp").drop_duplicates("timestamp", keep="last")
    if data.empty:
        return None, "NO_COMPLETED_CURRENT_SESSION_CANDLES", None

    latest_tick = data["last_tick_ist"].max()
    age_seconds = max(0.0, (current - latest_tick.to_pydatetime()).total_seconds())
    if age_seconds > stale_after_seconds:
        return None, "STALE_LIVE_TICK", None

    session_start = time(9, 15)
    opening_range_end = time(9, 45)
    opening_range = data[
        data["timestamp"].dt.time.ge(session_start)
        & data["timestamp"].dt.time.lt(opening_range_end)
    ]
    if len(opening_range) < 4 or opening_range["timestamp"].iloc[0].time() > time(9, 20):
        return None, "INCOMPLETE_OPENING_RANGE", None
    quality_bars = data[
        data["timestamp"].dt.time.lt(opening_range_end)
        | data["timestamp"].dt.time.ge(opening_range_end)
    ]
    invalid_volume = quality_bars["volume_quality"].str.contains(
        "PARTIAL|REBASE", case=False, regex=True
    )
    if invalid_volume.any():
        return None, "PARTIAL_OR_RESET_VOLUME_BASELINE", None
    if (opening_range["tick_count"] < 2).any():
        return None, "THIN_OPENING_RANGE_TICK_HISTORY", None

    post_opening = data[data["timestamp"].dt.time.ge(opening_range_end)]
    if len(post_opening) < 2:
        return None, "INSUFFICIENT_POST_OPENING_CANDLES", None

    previous_bars = post_opening.iloc[:-1].tail(3)
    last = post_opening.iloc[-1]
    if len(previous_bars) < 2 or float(previous_bars["volume"].median()) <= 0:
        return None, "INSUFFICIENT_VOLUME_BASELINE", None
    if int(last["tick_count"]) < 2 or (previous_bars["tick_count"] < 2).any():
        return None, "THIN_RECENT_CANDLE_TICK_HISTORY", None

    baseline_volume = float(previous_bars["volume"].median())
    relative_volume = _number(last["volume"]) / baseline_volume if baseline_volume > 0 else 0.0
    opening_high = float(opening_range["high"].max())
    opening_low = float(opening_range["low"].min())
    day_open = float(data.iloc[0]["open"])
    price = float(last["close"])
    if min(opening_high, opening_low, day_open, price) <= 0:
        return None, "INVALID_INTRADAY_PRICE", None

    day_change_pct = (price / day_open - 1.0) * 100.0
    distance_from_opening_high_pct = (price / opening_high - 1.0) * 100.0
    candle_range = max(float(last["high"]) - float(last["low"]), 0.0)
    close_strength = (
        (price - float(last["low"])) / candle_range if candle_range > 0 else 0.0
    )
    body_ratio = (
        abs(price - float(last["open"])) / candle_range if candle_range > 0 else 0.0
    )
    upper_wick_ratio = (
        (float(last["high"]) - max(float(last["open"]), price)) / candle_range
        if candle_range > 0 else 1.0
    )

    typical_price = (data["high"] + data["low"] + data["close"]) / 3.0
    total_volume = float(data["volume"].clip(lower=0).sum())
    vwap = (
        float((typical_price * data["volume"].clip(lower=0)).sum()) / total_volume
        if total_volume > 0 else 0.0
    )
    closes = data["close"].astype(float)
    ema3 = float(closes.ewm(span=3, adjust=False).mean().iloc[-1])
    ema8 = float(closes.ewm(span=8, adjust=False).mean().iloc[-1])
    trend_up = ema3 > ema8 and price > vwap > 0

    event = None
    if abs(day_change_pct) >= 10.0:
        event = {
            "symbol": symbol,
            "severity": "HIGH",
            "code": "TEN_PERCENT_MOVE_WATCH_ONLY",
            "headline": "10%+ intraday move — DO NOT CHASE",
            "day_change_pct": round(day_change_pct, 2),
            "note": "Large intraday expansion is an event alert, not a fresh entry signal.",
        }
        return None, "TEN_PERCENT_MOVE_WATCH_ONLY", event
    if abs(day_change_pct) >= 5.0:
        event = {
            "symbol": symbol,
            "severity": "MEDIUM",
            "code": "FIVE_TO_TEN_PERCENT_MOVE",
            "headline": "5–10% intraday momentum event — WATCH ONLY",
            "day_change_pct": round(day_change_pct, 2),
            "note": "Wait for consolidation; the scanner does not chase large intraday extensions.",
        }
        return None, "FIVE_TO_TEN_PERCENT_MOVE_WATCH_ONLY", event

    swept = (
        float(last["high"]) > opening_high * 1.0025
        and price < opening_high
        and upper_wick_ratio >= 0.45
        and relative_volume >= 1.5
    )
    if swept:
        event = {
            "symbol": symbol,
            "severity": "HIGH",
            "code": "POSSIBLE_OPENING_RANGE_LIQUIDITY_SWEEP",
            "headline": "Possible opening-range failed breakout",
            "day_change_pct": round(day_change_pct, 2),
            "note": "OHLCV pattern only; it does not establish manipulation or participant intent.",
        }
        return None, "POSSIBLE_LIQUIDITY_SWEEP", event

    if not trend_up:
        return None, "TREND_OR_VWAP_NOT_CONFIRMED", event
    if close_strength < 0.60 or body_ratio < 0.25:
        return None, "WEAK_LAST_CANDLE", event
    if relative_volume < 0.9:
        return None, "VOLUME_EXPANSION_NOT_CONFIRMED", event

    if 0.0 <= distance_from_opening_high_pct <= 1.25:
        setup = "OPENING_RANGE_BREAKOUT"
    elif -0.75 <= distance_from_opening_high_pct < 0.0:
        setup = "PRE-BREAKOUT"
    else:
        return None, "NOT_NEAR_OPENING_RANGE_HIGH", event

    recent_lows = float(post_opening.tail(3)["low"].min())
    stop = max(opening_high * 0.995, recent_lows)
    if stop >= price:
        return None, "INVALID_STOP_REFERENCE", event
    risk_pct = (price - stop) / price * 100.0
    if risk_pct > 2.5:
        return None, "RISK_OVER_2_5_PERCENT", event

    score = 50.0
    score += 12 if ema3 > ema8 else 0
    score += 12 if price > vwap else 0
    score += 10 if relative_volume >= 1.5 else (6 if relative_volume >= 1.1 else 3)
    score += 8 if close_strength >= 0.75 else 4
    score += 8 if setup == "OPENING_RANGE_BREAKOUT" else 4
    score = round(min(score, 100.0), 1)
    one_r = price - stop

    return {
        "symbol": str(symbol).upper().replace(".NS", ""),
        "setup": setup,
        "score": score,
        "scan_time_ist": current.strftime("%Y-%m-%d %H:%M:%S"),
        "candle_time_ist": last["timestamp"].isoformat(),
        "price": round(price, 2),
        "opening_range_high": round(opening_high, 2),
        "opening_range_low": round(opening_low, 2),
        "distance_from_or_high_pct": round(distance_from_opening_high_pct, 2),
        "vwap": round(vwap, 2),
        "ema3": round(ema3, 2),
        "ema8": round(ema8, 2),
        "relative_volume": round(relative_volume, 2),
        "day_change_pct": round(day_change_pct, 2),
        "close_strength": round(close_strength, 2),
        "risk_pct": round(risk_pct, 2),
        "entry_reference": round(price, 2),
        "stop_reference": round(stop, 2),
        "target_1_reference": round(price + one_r, 2),
        "target_2_reference": round(price + 2 * one_r, 2),
        "target_3_reference": round(price + 3 * one_r, 2),
        "last_tick_age_seconds": round(age_seconds, 1),
    }, setup, event


def scan_intraday_universe(
    candles: pd.DataFrame,
    *,
    expected_symbols: int,
    as_of: datetime,
    minimum_coverage_pct: float = 55.0,
) -> tuple[list[dict], list[dict], dict]:
    """Evaluate the active universe; suppress all candidates if feed coverage is poor."""
    if expected_symbols <= 0:
        raise ValueError("expected_symbols must be positive.")
    if not 0 < minimum_coverage_pct <= 100:
        raise ValueError("minimum_coverage_pct must be between 0 and 100.")
    current = as_of.astimezone(IST) if as_of.tzinfo else as_of
    if current.tzinfo is None:
        raise ValueError("as_of must be timezone-aware.")
    candidates: list[dict] = []
    diagnostics: list[dict] = []
    events: list[dict] = []
    observed = set()

    if candles is not None and not candles.empty and "symbol" in candles.columns:
        for symbol, frame in candles.groupby("symbol"):
            latest = pd.to_datetime(frame["last_tick_ist"], errors="coerce", utc=True).max()
            if pd.notna(latest) and (current - latest.to_pydatetime().astimezone(IST)).total_seconds() <= 180:
                observed.add(str(symbol))
            candidate, reason, event = evaluate_intraday_stock(
                str(symbol), frame, as_of=current
            )
            if event:
                events.append(event)
            if candidate:
                candidates.append(candidate)
                diagnostics.append({"symbol": str(symbol), "status": "CANDIDATE", "reason": reason, "score": candidate["score"]})
            else:
                diagnostics.append({"symbol": str(symbol), "status": "WATCH_ONLY" if event else "FILTERED", "reason": reason})

    coverage = 100.0 * len(observed) / expected_symbols
    complete = coverage >= minimum_coverage_pct
    if not complete:
        candidates = []
    candidates.sort(key=lambda row: (-row["score"], row["risk_pct"], row["symbol"]))
    summary = {
        "provider": "ANGELONE_SMARTAPI",
        "interval": "5m",
        "scan_status": "COMPLETE" if complete else "INCOMPLETE",
        "expected_symbols": expected_symbols,
        "symbols_with_recent_ticks": len(observed),
        "coverage_pct": round(coverage, 1),
        "candidate_count": len(candidates),
        "event_count": len(events),
        "minimum_coverage_pct": minimum_coverage_pct,
        "generated_at_ist": current.isoformat(),
    }
    return candidates, diagnostics, {**summary, "events": events}
